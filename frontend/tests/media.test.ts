import { afterEach, describe, expect, it, vi } from 'vitest';

import { openSignedUrl, setOpenerForTesting } from '@/lib/media';

afterEach(() => {
  setOpenerForTesting(null);
  vi.restoreAllMocks();
});

describe('openSignedUrl', () => {
  it('saves a same-origin signed URL through a download link, so the page stays even if storage fails', () => {
    const clicked: { href: string | null; download: boolean; attached: boolean }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ href: this.getAttribute('href'), download: this.hasAttribute('download'), attached: this.isConnected });
    });
    const url = `${window.location.origin}/kbt-media/video.mp4?X-Amz-Expires=300&X-Amz-Signature=abc`;

    expect(openSignedUrl(url)).toBe(true);

    expect(clicked).toEqual([{ href: url, download: true, attached: true }]);
    expect(document.querySelectorAll('a[download]')).toHaveLength(0); // removed again
  });

  it('opens nothing from another origin', () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);

    expect(openSignedUrl('https://storage.example.com/kbt-media/video.mp4?X-Amz-Signature=abc')).toBe(false);

    expect(click).not.toHaveBeenCalled();
  });
});
