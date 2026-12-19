import { afterEach, describe, expect, it, vi } from 'vitest';

import { defaultTitle, formatOf, sha256File, UploadFailed, uploadFile } from '@/lib/upload';

import { FakeXhr, installFakeXhr, openedRequests } from './fakeXhr';

/** Known SHA-256 vectors (FIPS 180-4 examples and the empty input). */
const ABC = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad';
const MILLION_A = 'cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0';
const EMPTY = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('sha256File', () => {
  it('matches the standard vectors', async () => {
    expect(await sha256File(new Blob(['abc']))).toBe(ABC);
    expect(await sha256File(new Blob([]))).toBe(EMPTY);
  });

  it('hashes in slices without changing the digest, reporting progress after each slice', async () => {
    const file = new Blob(['a'.repeat(1_000_000)]);
    const progress: number[] = [];
    // An odd slice size: the last slice is short and slice borders fall inside SHA-256 blocks.
    const digest = await sha256File(file, (hashed) => progress.push(hashed), { chunkBytes: 65_537 });

    expect(digest).toBe(MILLION_A);
    expect(progress).toHaveLength(Math.ceil(1_000_000 / 65_537));
    expect(progress.at(-1)).toBe(1_000_000);
    expect(progress.every((value, index) => index === 0 || value > (progress[index - 1] ?? 0))).toBe(true);
  });

  it('reads one slice at a time instead of the whole file', async () => {
    const file = new Blob(['x'.repeat(10_000)]);
    const slice = vi.spyOn(file, 'slice');

    await sha256File(file, undefined, { chunkBytes: 4096 });

    expect(slice.mock.calls).toEqual([
      [0, 4096],
      [4096, 8192],
      [8192, 10_000],
    ]);
  });

  it('stops between slices when cancelled', async () => {
    const controller = new AbortController();
    const file = new Blob(['y'.repeat(50_000)]);
    const seen: number[] = [];

    const hashing = sha256File(
      file,
      (hashed) => {
        seen.push(hashed);
        controller.abort();
      },
      { chunkBytes: 10_000, signal: controller.signal },
    );

    await expect(hashing).rejects.toMatchObject({ name: 'AbortError' });
    expect(seen).toEqual([10_000]);
  });

  it('refuses a slice size that would never finish', async () => {
    await expect(sha256File(new Blob(['z']), undefined, { chunkBytes: 0 })).rejects.toThrow(RangeError);
  });
});

describe('formatOf', () => {
  it('maps extensions to the kind and canonical MIME type the API expects', () => {
    expect(formatOf('Pagi di kebun.MP4')).toEqual({ kind: 'VIDEO', mime: 'video/mp4' });
    expect(formatOf('studio.mov')).toEqual({ kind: 'VIDEO', mime: 'video/quicktime' });
    expect(formatOf('etalase.jpeg')).toEqual({ kind: 'IMAGE', mime: 'image/jpeg' });
    expect(formatOf('jingle.mp3')).toEqual({ kind: 'AUDIO', mime: 'audio/mpeg' });
    expect(formatOf('suara.m4a')).toEqual({ kind: 'AUDIO', mime: 'audio/mp4' });
    expect(formatOf('.mp4')).toEqual({ kind: 'VIDEO', mime: 'video/mp4' });
  });

  it('refuses unknown extensions, names without one and prototype keys', () => {
    for (const name of ['catatan.pdf', 'tanpa-ekstensi', 'video.mp4.exe', 'x.constructor', 'x.__proto__', 'x.toString']) {
      expect(formatOf(name)).toBeNull();
    }
  });
});

describe('defaultTitle', () => {
  it('drops the extension and collapses whitespace', () => {
    expect(defaultTitle('Pagi  di\tkebun.mp4')).toBe('Pagi di kebun');
    expect(defaultTitle('.mp4')).toBe('.mp4');
  });

  it('keeps at most 200 characters without splitting one', () => {
    const title = defaultTitle(`${'☕'.repeat(250)}.mp4`);
    expect(Array.from(title)).toHaveLength(200);
    expect(title).toBe('☕'.repeat(200));
  });
});

const INTENT = {
  upload_url: 'http://localhost:3000/kbt-incoming/intents/abc?X-Amz-Signature=secret',
  method: 'PUT' as const,
  headers: { 'Content-Type': 'video/mp4' },
};

function current(): FakeXhr {
  if (!FakeXhr.last) {
    throw new Error('no request was opened');
  }
  return FakeXhr.last;
}

describe('uploadFile', () => {
  it('PUTs the file to the signed URL with exactly the signed headers and reports progress', async () => {
    installFakeXhr();
    const file = new Blob(['0123456789']);
    const progress: number[] = [];

    const upload = uploadFile(INTENT, file, { onProgress: (sent) => progress.push(sent) });
    const xhr = current();
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 4 });
    xhr.upload.onprogress?.({ lengthComputable: false, loaded: 7 });
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 10 });
    xhr.respond(200);

    await expect(upload).resolves.toBeUndefined();
    expect([xhr.method, xhr.url, xhr.headers, xhr.body]).toEqual(['PUT', INTENT.upload_url, INTENT.headers, file]);
    expect(progress).toEqual([4, 10]);
  });

  it.each([
    [403, 'rejected', 'Penyimpanan menolak file ini (tautan kedaluwarsa atau tidak cocok dengan file). Mulai upload lagi.'],
    [410, 'expired', 'Tautan upload sudah kedaluwarsa. Mulai upload lagi.'],
    [413, 'too_large', 'File lebih besar dari batas yang diterima penyimpanan.'],
    [503, 'unavailable', 'Penyimpanan sedang tidak tersedia. Coba beberapa saat lagi.'],
    [400, 'failed', 'Upload gagal. Coba lagi.'],
  ])('maps storage status %i to %s with a fixed Indonesian message', async (status, reason, message) => {
    installFakeXhr();
    const upload = uploadFile(INTENT, new Blob(['x']));
    current().respond(status);

    const failure = await upload.catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(UploadFailed);
    expect(failure).toMatchObject({ reason, status, message });
  });

  it('reports a lost connection', async () => {
    installFakeXhr();
    const upload = uploadFile(INTENT, new Blob(['x']));
    current().onerror?.();
    await expect(upload).rejects.toMatchObject({ reason: 'network', message: expect.stringContaining('Koneksi') });
  });

  it('aborts the transfer when cancelled', async () => {
    installFakeXhr();
    const controller = new AbortController();
    const upload = uploadFile(INTENT, new Blob(['x']), { signal: controller.signal });

    controller.abort();

    await expect(upload).rejects.toMatchObject({ reason: 'aborted', message: 'Upload dibatalkan.' });
    expect(current().aborted).toBe(true);
  });

  it('sends nothing to another origin or with another method', async () => {
    installFakeXhr();
    await expect(
      uploadFile({ ...INTENT, upload_url: 'https://storage.example.com/kbt-incoming/x' }, new Blob(['x'])),
    ).rejects.toMatchObject({ reason: 'rejected' });
    await expect(
      uploadFile({ ...INTENT, upload_url: 'javascript:alert(1)' }, new Blob(['x'])),
    ).rejects.toMatchObject({ reason: 'rejected' });
    await expect(
      uploadFile({ ...INTENT, method: 'POST' as unknown as 'PUT' }, new Blob(['x'])),
    ).rejects.toMatchObject({ reason: 'rejected' });
    expect(openedRequests()).toHaveLength(0);
  });
});
