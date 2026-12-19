import { sha256 } from '@noble/hashes/sha2.js';
import { bytesToHex } from '@noble/hashes/utils.js';

import type { MediaKind, UploadIntent } from './types';

/**
 * Direct uploads (docs/phase-2/DESIGN.md §4): the browser hashes the file, declares it to the API, PUTs
 * the bytes to the signed storage URL the API returns, then completes the upload. The API and the media
 * worker check everything again (size, type, hash, malware, decoding); the checks here only spare the user
 * a doomed upload.
 */

/** Files are read and hashed in 8 MiB slices, so a 2 GiB video is never held in memory at once. */
export const HASH_CHUNK_BYTES = 8 * 1024 * 1024;

export interface MediaFormat {
  kind: MediaKind;
  /** The canonical MIME type the API signs into the upload URL. */
  mime: string;
}

/** Mirrors FORMATS in backend/app/domains/media/declarations.py: file extension → kind and MIME type. */
export const MEDIA_FORMATS: Readonly<Record<string, MediaFormat>> = {
  mp4: { kind: 'VIDEO', mime: 'video/mp4' },
  mov: { kind: 'VIDEO', mime: 'video/quicktime' },
  png: { kind: 'IMAGE', mime: 'image/png' },
  jpg: { kind: 'IMAGE', mime: 'image/jpeg' },
  jpeg: { kind: 'IMAGE', mime: 'image/jpeg' },
  mp3: { kind: 'AUDIO', mime: 'audio/mpeg' },
  wav: { kind: 'AUDIO', mime: 'audio/wav' },
  m4a: { kind: 'AUDIO', mime: 'audio/mp4' },
};

/** Size limits per kind (backend/app/domains/media/limits.py). */
export const MAX_UPLOAD_BYTES: Readonly<Record<MediaKind, number>> = {
  VIDEO: 2 * 1024 ** 3 - 3, // ClamAV scans files below 2 GiB only
  IMAGE: 50 * 1024 ** 2,
  AUDIO: 200 * 1024 ** 2,
};

/** For the `accept` attribute of the file input. */
export const ACCEPTED_FILE_TYPES = Object.keys(MEDIA_FORMATS)
  .map((extension) => `.${extension}`)
  .join(',');

/** The format a file name declares, or null when the API would refuse its extension. */
export function formatOf(filename: string): MediaFormat | null {
  const dot = filename.lastIndexOf('.');
  if (dot < 0) {
    return null;
  }
  const extension = filename.slice(dot + 1).toLowerCase();
  // Own keys only: "x.constructor" must not find Object.prototype.constructor.
  return Object.hasOwn(MEDIA_FORMATS, extension) ? (MEDIA_FORMATS[extension] ?? null) : null;
}

/** The title an upload starts with: the file name without its extension, cut to the API's 200 characters. */
export function defaultTitle(filename: string): string {
  const dot = filename.lastIndexOf('.');
  const base = (dot > 0 ? filename.slice(0, dot) : filename).replace(/\s+/g, ' ').trim();
  return Array.from(base).slice(0, 200).join('');
}

/**
 * SHA-256 of a file as 64 lowercase hex digits, read slice by slice. `onProgress` receives the number of
 * bytes hashed so far; `signal` stops between slices (the promise then rejects with the abort reason).
 */
export async function sha256File(
  file: Blob,
  onProgress?: (hashedBytes: number) => void,
  options: { chunkBytes?: number; signal?: AbortSignal } = {},
): Promise<string> {
  const chunkBytes = options.chunkBytes ?? HASH_CHUNK_BYTES;
  if (!Number.isInteger(chunkBytes) || chunkBytes <= 0) {
    throw new RangeError('chunkBytes must be a positive integer');
  }
  const hash = sha256.create();
  for (let offset = 0; offset < file.size; offset += chunkBytes) {
    options.signal?.throwIfAborted();
    const end = Math.min(offset + chunkBytes, file.size);
    hash.update(new Uint8Array(await file.slice(offset, end).arrayBuffer()));
    onProgress?.(end);
  }
  options.signal?.throwIfAborted();
  return bytesToHex(hash.digest());
}

export type UploadFailure = 'expired' | 'rejected' | 'too_large' | 'unavailable' | 'network' | 'aborted' | 'failed';

const UPLOAD_FAILURE_MESSAGES: Record<UploadFailure, string> = {
  expired: 'Tautan upload sudah kedaluwarsa. Mulai upload lagi.',
  rejected: 'Penyimpanan menolak file ini (tautan kedaluwarsa atau tidak cocok dengan file). Mulai upload lagi.',
  too_large: 'File lebih besar dari batas yang diterima penyimpanan.',
  unavailable: 'Penyimpanan sedang tidak tersedia. Coba beberapa saat lagi.',
  network: 'Koneksi ke penyimpanan terputus. Periksa jaringan Anda lalu coba lagi.',
  aborted: 'Upload dibatalkan.',
  failed: 'Upload gagal. Coba lagi.',
};

/** A failed PUT to storage. The message is fixed Indonesian text; storage responses are never shown. */
export class UploadFailed extends Error {
  readonly reason: UploadFailure;
  readonly status: number;

  constructor(reason: UploadFailure, status = 0) {
    super(UPLOAD_FAILURE_MESSAGES[reason]);
    this.name = 'UploadFailed';
    this.reason = reason;
    this.status = status;
  }
}

function failureFor(status: number): UploadFailure {
  if (status === 403) {
    return 'rejected'; // the signature expired, or the request does not match it (size, type)
  }
  if (status === 410) {
    return 'expired';
  }
  if (status === 413) {
    return 'too_large';
  }
  if (status >= 500) {
    return 'unavailable';
  }
  return 'failed';
}

/** Signed storage URLs are same-origin (the edge forwards them to storage); anything else is refused. */
export function isSameOrigin(url: string): boolean {
  try {
    return new URL(url, window.location.origin).origin === window.location.origin;
  } catch {
    return false;
  }
}

/**
 * PUTs `file` to the intent's signed URL with exactly the intent's headers (the signature covers them).
 * `onProgress` receives the bytes sent so far; aborting `signal` cancels the transfer.
 */
export function uploadFile(
  intent: Pick<UploadIntent, 'upload_url' | 'method' | 'headers'>,
  file: Blob,
  options: { onProgress?: (sentBytes: number) => void; signal?: AbortSignal } = {},
): Promise<void> {
  return new Promise((resolve, reject) => {
    const { signal, onProgress } = options;
    if (signal?.aborted) {
      reject(new UploadFailed('aborted'));
      return;
    }
    if (intent.method !== 'PUT' || !isSameOrigin(intent.upload_url)) {
      reject(new UploadFailed('rejected'));
      return;
    }
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    const settle = (finish: () => void) => {
      signal?.removeEventListener('abort', abort);
      finish();
    };
    xhr.open('PUT', intent.upload_url);
    for (const [name, value] of Object.entries(intent.headers)) {
      xhr.setRequestHeader(name, value);
    }
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onProgress?.(event.loaded);
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        settle(resolve);
      } else {
        settle(() => reject(new UploadFailed(failureFor(xhr.status), xhr.status)));
      }
    };
    xhr.onerror = () => settle(() => reject(new UploadFailed('network')));
    xhr.ontimeout = () => settle(() => reject(new UploadFailed('network')));
    xhr.onabort = () => settle(() => reject(new UploadFailed('aborted')));
    signal?.addEventListener('abort', abort, { once: true });
    xhr.send(file);
  });
}
