import { isSameOrigin } from './upload';

/**
 * Saves a signed storage URL as a download, through a link with the `download` attribute (it applies to
 * same-origin URLs, the only ones opened): the page does not navigate, so it stays as it is when storage
 * answers with an error (an expired signature, say), which the browser then shows as a failed download.
 */
type Opener = (url: string) => void;

const defaultOpener: Opener = (url) => {
  const link = document.createElement('a');
  link.href = url;
  link.download = '';
  link.rel = 'noopener';
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
};

let opener: Opener = defaultOpener;

/** Test seam: replace how a signed URL is opened. Pass null to reset. */
export function setOpenerForTesting(fn: Opener | null): void {
  opener = fn ?? defaultOpener;
}

/** False (and nothing opened) when the URL is not same-origin. */
export function openSignedUrl(url: string): boolean {
  if (!isSameOrigin(url)) {
    return false;
  }
  opener(url);
  return true;
}

type BlobSaver = (blob: Blob, filename: string) => void;

const defaultBlobSaver: BlobSaver = (blob, filename) => {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.rel = 'noopener';
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
};

let blobSaver: BlobSaver = defaultBlobSaver;

/** Test seam: replace how a downloaded file is saved. Pass null to reset. */
export function setBlobSaverForTesting(fn: BlobSaver | null): void {
  blobSaver = fn ?? defaultBlobSaver;
}

/** Lets the browser save a file the page received (a CSV export) under `filename`, without navigating. */
export function saveBlob(blob: Blob, filename: string): void {
  blobSaver(blob, filename);
}
