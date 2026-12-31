'use client';

import { useImperativeHandle, useRef, useState, type Ref, type SyntheticEvent } from 'react';

import type { SignedUrl } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { buttonClass, cx, ErrorBanner } from '../ui';

/** A URL lives 5 minutes; a player that fails sooner than this after a refresh is really broken. */
export const MIN_REFRESH_INTERVAL_MS = 60_000;
/** A URL this close to the end of its life is renewed before the player reads from it again. */
const EXPIRY_MARGIN_MS = 5_000;

interface Source {
  url: string;
  /**
   * When the URL stops working, by this browser's clock: its lifetime counted from when it was requested
   * (a little early, never late), so a clock that disagrees with the server's changes nothing. 0: unknown,
   * renewed only when playback fails.
   */
  deadline: number;
  /** Only the first URL starts on its own; a renewed one continues as `Resume` says. */
  autoplay: boolean;
}

/** What a review panel may do with the player: read the position, and show a moment of the video. */
export interface PlayerHandle {
  /** The position shown now, in seconds; null while no video is loaded. */
  currentTime(): number | null;
  /** Shows `at` (seconds), paused. A video not loaded yet is loaded first (one signed URL, as play does). */
  seek(at: number): void;
}

/** Where playback continues on the next URL, and whether it was playing. */
interface Resume {
  at: number;
  playing: boolean;
}

/**
 * Plays a video from short-lived signed URLs that `fetchUrl` requests from the API (each request is
 * authorized, counted and, for full-resolution files, audited), so nothing is requested until the user
 * presses play. A URL about to expire is replaced before the player reads from it again (play after a
 * pause, a seek, or waiting for more of the file), and one that stops working mid-playback is replaced
 * too: playback continues at the same position (`currentTime`), still playing if it was. The replaced
 * URL's own failures are expected and ignored. A second failure within a minute is shown instead of
 * retried, so a broken file never turns into a stream of signed (and counted) URLs.
 */
export function VideoPlayer({
  fetchUrl,
  playLabel,
  poster,
  describeError,
  testId = 'video-player',
  frameClass = 'aspect-video w-full',
  ref,
}: {
  fetchUrl: () => Promise<SignedUrl>;
  playLabel: string;
  poster?: string;
  describeError: (error: unknown) => string;
  testId?: string;
  /** The shape and size of the picture; the default is a landscape video as wide as its place. */
  frameClass?: string;
  ref?: Ref<PlayerHandle>;
}) {
  const [source, setSource] = useState<Source | null>(null);
  const [resume, setResume] = useState<Resume | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [failed, setFailed] = useState(false);
  const lastRefresh = useRef(0);
  // Failures while a new URL is being signed, or from an element still showing the URL it replaced, are
  // expected: that element is about to be swapped out.
  const renewing = useRef(false);
  const currentUrl = useRef<string | null>(null);
  const video = useRef<HTMLVideoElement | null>(null);

  async function load(autoplay: boolean): Promise<void> {
    setBusy(true);
    setError(undefined);
    setFailed(false);
    renewing.current = true;
    try {
      const requestedAt = Date.now();
      lastRefresh.current = requestedAt;
      const signed = await fetchUrl();
      if (!isSameOrigin(signed.url)) {
        currentUrl.current = null;
        setSource(null);
        setFailed(true);
        return;
      }
      const lifetime = signed.expires_in_seconds;
      const deadline = Number.isFinite(lifetime) && lifetime > 0 ? requestedAt + lifetime * 1_000 : 0;
      currentUrl.current = signed.url;
      setSource({ url: signed.url, deadline, autoplay });
    } catch (caught) {
      currentUrl.current = null;
      setSource(null);
      setError(caught);
    } finally {
      renewing.current = false;
      setBusy(false);
    }
  }

  useImperativeHandle(ref, () => ({
    currentTime: () => video.current?.currentTime ?? null,
    seek: (at: number) => {
      const element = video.current;
      if (element) {
        // A URL at the end of its life is renewed by the seek itself (onSeeking), at this position.
        element.pause();
        element.currentTime = at;
        return;
      }
      if (renewing.current) {
        return;
      }
      setResume({ at, playing: false });
      void load(false);
    },
  }));

  function canRenew(): boolean {
    return Date.now() - lastRefresh.current >= MIN_REFRESH_INTERVAL_MS;
  }

  function expiring(): boolean {
    return source !== null && source.deadline > 0 && Date.now() >= source.deadline - EXPIRY_MARGIN_MS;
  }

  /** Swaps in a new URL before the player reads from one at the end of its life. */
  function renewBeforeReading(element: HTMLVideoElement, playing: boolean) {
    if (renewing.current || !expiring() || !canRenew()) {
      return;
    }
    element.pause();
    setResume({ at: element.currentTime, playing });
    void load(false);
  }

  // The URL stopped working (expired mid-playback, storage hiccup): sign a new one, keep the position.
  function onError(event: SyntheticEvent<HTMLVideoElement>) {
    const element = event.currentTarget;
    if (renewing.current || element.getAttribute('src') !== currentUrl.current) {
      return;
    }
    if (!canRenew()) {
      setResume(null);
      setSource(null);
      setFailed(true);
      return;
    }
    setResume({ at: element.currentTime, playing: !element.paused });
    void load(false);
  }

  // Playing again after a long pause: the URL may be dead already, so renew it first.
  function onPlay(event: SyntheticEvent<HTMLVideoElement>) {
    renewBeforeReading(event.currentTarget, true);
  }

  // A seek, or playback waiting for more of the file: the player is about to read from the URL.
  function onSeekingOrWaiting(event: SyntheticEvent<HTMLVideoElement>) {
    const element = event.currentTarget;
    renewBeforeReading(element, !element.paused);
  }

  function onLoadedMetadata(event: SyntheticEvent<HTMLVideoElement>) {
    const element = event.currentTarget;
    if (!resume) {
      return;
    }
    setResume(null);
    if (resume.at > 0) {
      element.currentTime = resume.at;
    }
    if (resume.playing && element.paused) {
      // A browser may refuse to start playback on its own; the controls stay usable.
      Promise.resolve(element.play()).catch(() => undefined);
    }
  }

  return (
    <div className="space-y-3">
      {source === null ? (
        <div className="space-y-3">
          {poster ? (
            // A signed, short-lived same-origin URL: Next.js must not fetch, optimize or cache it.
            // eslint-disable-next-line @next/next/no-img-element
            <img src={poster} alt="" className={cx(frameClass, 'rounded-lg bg-black object-contain')} />
          ) : null}
          <button type="button" className={buttonClass.primary} onClick={() => void load(true)} disabled={busy}>
            {busy ? 'Memuat…' : playLabel}
          </button>
        </div>
      ) : (
        <video
          key={source.url}
          ref={video}
          src={source.url}
          poster={poster}
          controls
          autoPlay={source.autoplay}
          playsInline
          preload="metadata"
          className={cx(frameClass, 'rounded-lg bg-black')}
          data-testid={testId}
          onError={onError}
          onPlay={onPlay}
          onSeeking={onSeekingOrWaiting}
          onWaiting={onSeekingOrWaiting}
          onLoadedMetadata={onLoadedMetadata}
        />
      )}
      {failed ? <ErrorBanner message="Video tidak dapat diputar. Coba lagi beberapa saat lagi." /> : null}
      {error ? <ErrorBanner message={describeError(error)} /> : null}
    </div>
  );
}
