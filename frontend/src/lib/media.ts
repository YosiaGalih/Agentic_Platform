import { isSameOrigin } from './upload';

/**
 * Opens a signed storage URL in the current tab. Originals are signed with `Content-Disposition:
 * attachment`, so the browser saves the file and the page stays. Only same-origin URLs are opened.
 */
type Opener = (url: string) => void;

const defaultOpener: Opener = (url) => {
  window.location.assign(url);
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
