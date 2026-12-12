"""Private object storage over the S3 API (VersityGW locally; docs/phase-2/DESIGN.md section 4).

Two clients share one service account. The signer builds URLs for the browser against the public origin
(``APP_BASE_URL``): the edge forwards ``/kbt-incoming/`` and ``/kbt-media/`` to storage with the Host header
unchanged, and SigV4 binds the host. The I/O client talks to the internal endpoint (media worker only; the
API signs but never connects). A signed URL is a bearer secret for its lifetime: never log, audit or store
one.

Object keys are always built by the server from UUIDs (never from user input).
"""

from __future__ import annotations

import asyncio
import functools
import re
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Literal
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr

from app.core.config import storage_credentials_pair

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


@dataclass(frozen=True, slots=True)
class Buckets:
    incoming: str = "kbt-incoming"  # browser uploads land here (unscanned), keyed by upload intent
    media: str = "kbt-media"  # scanned originals, derivatives and render outputs
    quarantine: str = "kbt-quarantine"  # files the scanner flagged, kept for review


BUCKETS = Buckets()

Disposition = Literal["inline", "attachment"]


@dataclass(frozen=True, slots=True)
class ObjectHead:
    size: int
    content_type: str | None


class StorageError(Exception):
    """Base class. Messages carry an error code or class name only, never a URL, key material or body."""


class StorageUnavailable(StorageError):
    """Storage is unreachable, refused the request or failed: retry later; never treat as success."""


class ObjectNotFound(StorageError):
    """The object does not exist (e.g. an upload that never finished)."""


class ObjectTooLarge(StorageError):
    """The object is larger than the caller allows; nothing is kept."""


_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})
_CHUNK_BYTES = 1024 * 1024


class ObjectStorage:
    def __init__(
        self, *, endpoint_url: str, public_base_url: str, credentials: SecretStr, region: str
    ) -> None:
        access_key, secret = storage_credentials_pair(credentials)
        self._signer = s3_client(public_base_url, access_key=access_key, secret=secret, region=region)
        self._io = s3_client(
            endpoint_url, access_key=access_key, secret=secret, region=region, read_timeout=120
        )

    # ------------------------------------------------------------------ signed URLs (no network)
    def presign_put(self, bucket: str, key: str, *, size: int, content_type: str, expires_in: int) -> str:
        """URL for one PUT of exactly ``size`` bytes of ``content_type``: both headers are signed, so a
        different length or type is refused by storage. Checked when the request starts: an upload that
        began before expiry may finish after it."""
        return self._signer.generate_presigned_url(
            "put_object",
            Params={"Bucket": bucket, "Key": key, "ContentLength": size, "ContentType": content_type},
            ExpiresIn=expires_in,
            HttpMethod="PUT",
        )

    def presign_get(
        self,
        bucket: str,
        key: str,
        *,
        expires_in: int,
        content_type: str,
        disposition: Disposition,
        filename: str | None,
    ) -> str:
        """URL for GET of one object. Storage answers with the signed Content-Type and
        Content-Disposition, whatever was uploaded. The method is part of the signature: a HEAD with this
        URL is refused (403), so a client that needs HEAD must be given a URL signed for it."""
        return self._signer.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": bucket,
                "Key": key,
                "ResponseContentType": content_type,
                "ResponseContentDisposition": content_disposition(disposition, filename),
            },
            ExpiresIn=expires_in,
        )

    # ------------------------------------------------------------------ I/O (media worker)
    async def head(self, bucket: str, key: str) -> ObjectHead | None:
        try:
            response = await asyncio.to_thread(self._io.head_object, Bucket=bucket, Key=key)
        except ClientError as error:
            if _error_code(error) in _NOT_FOUND_CODES:
                return None
            raise StorageUnavailable(_error_code(error)) from None
        except BotoCoreError as error:
            raise StorageUnavailable(type(error).__name__) from None
        return ObjectHead(size=response["ContentLength"], content_type=response.get("ContentType"))

    async def download(self, bucket: str, key: str, dest: Path, *, max_bytes: int) -> int:
        """Stream the object into a new file ``dest`` (never overwritten) and return its size. Larger than
        ``max_bytes`` raises ObjectTooLarge; on any failure the partial file is removed."""
        return await asyncio.to_thread(self._download, bucket, key, dest, max_bytes)

    async def download_into(self, bucket: str, key: str, handle: BinaryIO, *, max_bytes: int) -> int:
        """Stream the object into an open, empty file and return its size. The caller owns the file: it is
        never reopened by name (the media worker keeps the descriptor of a file in the shared spool).
        Larger than ``max_bytes`` raises ObjectTooLarge after at most ``max_bytes`` were written."""
        return await asyncio.to_thread(self._download_into, bucket, key, handle, max_bytes)

    async def upload(self, bucket: str, key: str, src: Path, *, content_type: str) -> None:
        await asyncio.to_thread(self._upload, bucket, key, src, content_type)

    async def upload_from(self, bucket: str, key: str, handle: BinaryIO, *, content_type: str) -> None:
        """Store the whole content of an open file (from its start), without reopening it by name."""
        await asyncio.to_thread(self._upload_from, bucket, key, handle, content_type)

    async def delete(self, bucket: str, key: str) -> None:
        """Remove the object; an object that is already gone counts as removed."""
        try:
            await asyncio.to_thread(self._io.delete_object, Bucket=bucket, Key=key)
        except ClientError as error:
            if _error_code(error) not in _NOT_FOUND_CODES:
                raise StorageUnavailable(_error_code(error)) from None
        except BotoCoreError as error:
            raise StorageUnavailable(type(error).__name__) from None

    def _download(self, bucket: str, key: str, dest: Path, max_bytes: int) -> int:
        try:
            with dest.open("xb") as handle:  # exclusive: never follows or replaces an existing file
                return self._download_into(bucket, key, handle, max_bytes)
        except FileExistsError:
            raise
        except BaseException:
            dest.unlink(missing_ok=True)
            raise

    def _download_into(self, bucket: str, key: str, handle: BinaryIO, max_bytes: int) -> int:
        try:
            response = self._io.get_object(Bucket=bucket, Key=key)
        except ClientError as error:
            if _error_code(error) in _NOT_FOUND_CODES:
                raise ObjectNotFound(key) from None
            raise StorageUnavailable(_error_code(error)) from None
        except BotoCoreError as error:
            raise StorageUnavailable(type(error).__name__) from None
        body = response["Body"]
        written = 0
        try:
            if response["ContentLength"] > max_bytes:
                raise ObjectTooLarge(key)
            for chunk in body.iter_chunks(_CHUNK_BYTES):
                written += len(chunk)
                if written > max_bytes:
                    raise ObjectTooLarge(key)
                handle.write(chunk)
            handle.flush()
        except BotoCoreError as error:
            raise StorageUnavailable(type(error).__name__) from None
        finally:
            body.close()
        return written

    def _upload(self, bucket: str, key: str, src: Path, content_type: str) -> None:
        with src.open("rb") as handle:
            self._upload_from(bucket, key, handle, content_type)

    def _upload_from(self, bucket: str, key: str, handle: BinaryIO, content_type: str) -> None:
        try:
            handle.seek(0)
            self._io.put_object(Bucket=bucket, Key=key, Body=handle, ContentType=content_type)
        except ClientError as error:
            raise StorageUnavailable(_error_code(error)) from None
        except BotoCoreError as error:
            raise StorageUnavailable(type(error).__name__) from None


_SESSION_LOCK = threading.Lock()


@functools.cache
def _shared_session() -> boto3.session.Session:
    # One session for every client: it caches the S3 service model, which takes about 50 ms to load.
    # Credentials are given to each client explicitly, never looked up in the environment or ~/.aws.
    return boto3.session.Session()


def s3_client(
    endpoint_url: str, *, access_key: str, secret: str, region: str, read_timeout: int = 30, attempts: int = 3
) -> S3Client:
    """An S3 client for VersityGW: SigV4, path-style URLs, and no SDK checksums ("when_required"), which
    neither the gateway nor a browser repeating a signed request would send."""
    config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        connect_timeout=5,
        read_timeout=read_timeout,
        retries={"max_attempts": attempts, "mode": "standard"},
    )
    with _SESSION_LOCK:  # sessions are not thread-safe; the clients they create are
        return _shared_session().client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret,
            config=config,
        )


def _error_code(error: ClientError) -> str:
    return str(error.response.get("Error", {}).get("Code", "unknown"))


# ---------------------------------------------------------------------- Content-Disposition
_FALLBACK_MAX = 150  # ASCII filename="..." (legacy clients)
_ENCODED_MAX = 200  # characters of the original name kept in filename*=UTF-8''...
_FALLBACK_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_SPACES = re.compile(r"\s+")


def content_disposition(disposition: Disposition, filename: str | None) -> str:
    """A header value that is safe whatever the stored name contains (quotes, ``;``, CR/LF, emoji,
    bidi controls, 400 characters): an ASCII ``filename`` fallback plus RFC 8187 ``filename*``."""
    if disposition not in ("inline", "attachment"):
        raise ValueError("disposition must be inline or attachment")
    name = _visible(filename or "")
    if not name:
        return disposition
    fallback = _ascii_fallback(name)
    encoded = quote(_truncate(name, _ENCODED_MAX), safe="")
    return f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


def _visible(name: str) -> str:
    """Drop control, format (bidi, zero-width), surrogate and unassigned characters; collapse whitespace."""
    kept = (" " if char.isspace() else char for char in name)
    cleaned = "".join(char for char in kept if unicodedata.category(char)[0] != "C")
    return _SPACES.sub(" ", cleaned).strip(" .")


def _ascii_fallback(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"_+", "_", _SPACES.sub(" ", _FALLBACK_UNSAFE.sub("_", ascii_name)))
    match = _EXTENSION.search(ascii_name)  # before stripping: "视频.mp4" keeps ".mp4" (-> "file.mp4")
    extension = match.group(0) if match else ""
    stem = ascii_name[: len(ascii_name) - len(extension)].strip(" ._") or "file"
    return stem[: _FALLBACK_MAX - len(extension)].rstrip(" ._") + extension


def _truncate(name: str, limit: int) -> str:
    if len(name) <= limit:
        return name
    match = _EXTENSION.search(name)
    extension = match.group(0) if match else ""
    return name[: limit - len(extension)] + extension
