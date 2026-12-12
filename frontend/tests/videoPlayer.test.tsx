import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MIN_REFRESH_INTERVAL_MS, VideoPlayer } from '@/components/studio/VideoPlayer';
import type { SignedUrl } from '@/lib/types';

import { signed } from './fixtures';

/** When the first URL is signed; `signed()` URLs expire five minutes later. */
const T0 = Date.parse('2026-01-01T00:00:00Z');

function urls(): { fetchUrl: ReturnType<typeof vi.fn<() => Promise<SignedUrl>>>; count: () => number } {
  let count = 0;
  const fetchUrl = vi.fn(async () => {
    count += 1;
    return signed(`render-${count}.mp4`);
  });
  return { fetchUrl, count: () => count };
}

function renderPlayer(fetchUrl: () => Promise<SignedUrl>) {
  render(
    <VideoPlayer
      fetchUrl={fetchUrl}
      playLabel="Putar v1"
      describeError={() => 'Video tidak tersedia.'}
      testId="player"
    />,
  );
}

/** jsdom has no media pipeline: `paused` is always true and play()/pause() are not implemented. */
function setPlaying(video: HTMLElement, playing: boolean) {
  Object.defineProperty(video, 'paused', { configurable: true, value: !playing });
}

let play: ReturnType<typeof vi.fn>;
let pause: ReturnType<typeof vi.fn>;

beforeEach(() => {
  play = vi.fn(() => Promise.resolve());
  pause = vi.fn();
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(play as unknown as () => Promise<void>);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(pause as unknown as () => void);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Video player with short-lived URLs', () => {
  it('signs nothing until play is pressed, then plays the signed URL', async () => {
    const user = userEvent.setup();
    const { fetchUrl } = urls();
    renderPlayer(fetchUrl);

    expect(fetchUrl).not.toHaveBeenCalled();
    expect(screen.queryByTestId('player')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Putar v1' }));

    const video = (await screen.findByTestId('player')) as HTMLVideoElement;
    expect(video).toHaveAttribute('src', signed('render-1.mp4').url);
    expect(video.autoplay).toBe(true);
    expect(fetchUrl).toHaveBeenCalledTimes(1);
  });

  it('signs a new URL when playback fails, and continues at the same position, still playing', async () => {
    const user = userEvent.setup();
    const { fetchUrl } = urls();
    const now = vi.spyOn(Date, 'now').mockReturnValue(T0);
    renderPlayer(fetchUrl);
    await user.click(screen.getByRole('button', { name: 'Putar v1' }));
    const first = (await screen.findByTestId('player')) as HTMLVideoElement;

    first.currentTime = 42.5;
    setPlaying(first, true);
    now.mockReturnValue(T0 + MIN_REFRESH_INTERVAL_MS + 1_000);
    fireEvent.error(first);

    await waitFor(() => expect(screen.getByTestId('player')).toHaveAttribute('src', signed('render-2.mp4').url));
    const second = screen.getByTestId('player') as HTMLVideoElement;
    expect(second).not.toBe(first);
    // The renewed URL does not start on its own from the beginning: it seeks first, then plays.
    expect(second.autoplay).toBe(false);
    fireEvent.loadedMetadata(second);
    expect(second.currentTime).toBe(42.5);
    expect(play).toHaveBeenCalledTimes(1);

    // Metadata loading again (e.g. the user seeks) does not jump back.
    second.currentTime = 50;
    fireEvent.loadedMetadata(second);
    expect(second.currentTime).toBe(50);
    expect(play).toHaveBeenCalledTimes(1);
  });

  it('keeps a paused video paused at its position on the new URL', async () => {
    const user = userEvent.setup();
    const { fetchUrl } = urls();
    const now = vi.spyOn(Date, 'now').mockReturnValue(T0);
    renderPlayer(fetchUrl);
    await user.click(screen.getByRole('button', { name: 'Putar v1' }));
    const first = (await screen.findByTestId('player')) as HTMLVideoElement;

    first.currentTime = 12;
    setPlaying(first, false);
    now.mockReturnValue(T0 + 4 * 60_000);
    fireEvent.error(first);
    await waitFor(() => expect(screen.getByTestId('player')).toHaveAttribute('src', signed('render-2.mp4').url));
    const second = screen.getByTestId('player') as HTMLVideoElement;
    fireEvent.loadedMetadata(second);

    expect(second.currentTime).toBe(12);
    expect(play).not.toHaveBeenCalled();
  });

  it('shows a failure instead of signing again when the new URL fails within a minute', async () => {
    const user = userEvent.setup();
    const { fetchUrl } = urls();
    const now = vi.spyOn(Date, 'now').mockReturnValue(T0);
    renderPlayer(fetchUrl);
    await user.click(screen.getByRole('button', { name: 'Putar v1' }));

    now.mockReturnValue(T0 + 30_000);
    fireEvent.error(await screen.findByTestId('player'));

    expect(await screen.findByText('Video tidak dapat diputar. Coba lagi beberapa saat lagi.')).toBeInTheDocument();
    expect(screen.queryByTestId('player')).not.toBeInTheDocument();
    expect(fetchUrl).toHaveBeenCalledTimes(1);

    // Pressing play again is the user's choice: it signs a new URL.
    await user.click(screen.getByRole('button', { name: 'Putar v1' }));
    expect(await screen.findByTestId('player')).toHaveAttribute('src', signed('render-2.mp4').url);
    expect(screen.queryByText('Video tidak dapat diputar. Coba lagi beberapa saat lagi.')).not.toBeInTheDocument();
  });

  it('renews a URL about to expire before playing again after a long pause', async () => {
    const user = userEvent.setup();
    const { fetchUrl } = urls();
    const now = vi.spyOn(Date, 'now').mockReturnValue(T0);
    renderPlayer(fetchUrl);
    await user.click(screen.getByRole('button', { name: 'Putar v1' }));
    const first = (await screen.findByTestId('player')) as HTMLVideoElement;

    // Playing within the URL's life needs no new URL.
    now.mockReturnValue(T0 + 2 * 60_000);
    fireEvent.play(first);
    expect(fetchUrl).toHaveBeenCalledTimes(1);

    first.currentTime = 7;
    now.mockReturnValue(T0 + 5 * 60_000 - 2_000);
    fireEvent.play(first);

    expect(pause).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByTestId('player')).toHaveAttribute('src', signed('render-2.mp4').url));
    const second = screen.getByTestId('player') as HTMLVideoElement;
    fireEvent.loadedMetadata(second);
    expect(second.currentTime).toBe(7);
    expect(play).toHaveBeenCalledTimes(1);
  });

  it('never plays a URL from another origin', async () => {
    const user = userEvent.setup();
    const fetchUrl = vi.fn(async () => ({ url: 'https://evil.example/render.mp4', expires_at: '2026-01-01T00:05:00Z' }));
    renderPlayer(fetchUrl);

    await user.click(screen.getByRole('button', { name: 'Putar v1' }));

    expect(await screen.findByText('Video tidak dapat diputar. Coba lagi beberapa saat lagi.')).toBeInTheDocument();
    expect(screen.queryByTestId('player')).not.toBeInTheDocument();
  });

  it('says why the URL could not be signed and lets the user try again', async () => {
    const user = userEvent.setup();
    const fetchUrl = vi.fn<() => Promise<SignedUrl>>().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(signed('render-1.mp4'));
    renderPlayer(fetchUrl);

    await user.click(screen.getByRole('button', { name: 'Putar v1' }));
    expect(await screen.findByText('Video tidak tersedia.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Putar v1' }));
    expect(await screen.findByTestId('player')).toHaveAttribute('src', signed('render-1.mp4').url);
    expect(screen.queryByText('Video tidak tersedia.')).not.toBeInTheDocument();
  });
});
