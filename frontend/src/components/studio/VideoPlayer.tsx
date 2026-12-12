'use client';

import { useRef, useState, type SyntheticEvent } from 'react';

import type { SignedUrl } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { buttonClass, ErrorBanner } from '../ui';

/** A URL lives 5 minutes; a player that fails sooner than this after a refresh is really broken. */
export const MIN_REFRESH_INTERVAL_MS = 60_000;
/** A URL this close to its expiry is renewed before playback starts again. */
const EXPIRY_MARGIN_MS = 5_000;

interface Source {
  url: string;
  expiresAt: number;
  /** Only the first URL starts on its own; a renewed one continues as `Resume` says. */
  autoplay: boolean;
}

/** Where playback continues on the next URL, and whether it was playing. */
interface Resume {
  at: number;
  playing: boolean;
}

/**
 * Plays a video from short-lived signed URLs that `fetchUrl` requests from the API (each request is
 * authorized, counted and, for full-resolution files, audited), so nothing is requested until the user
 * presses play. A URL that expired while the video was paused, or that stops working mid-playback, is
 * replaced by a new one and playback continues at the same position (`currentTime`), still playing if it
 * was. A second failure within a minute is shown instead of retried.
 */
export function VideoPlayer({
  fetchUrl,
  playLabel,
  poster,
  describeError,
  testId = 'video-player',
}: {
  fetchUrl: () => Promise<SignedUrl>;
  playLabel: string;
  poster?: string;
  describeError: (error: unknown) => string;
  testId?: string;
}) {
  const [source, setSource] = useState<Source | null>(null);
  const [resume, setResume] = useState<Resume | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [failed, setFailed] = useState(false);
  const lastRefresh = useRef(0);

  async function load(autoplay: boolean): Promise<void> {
    setBusy(true);
    setError(undefined);
    setFailed(false);
    try {
      lastRefresh.current = Date.now();
      const signed = await fetchUrl();
      if (!isSameOrigin(signed.url)) {
        setSource(null);
        setFailed(true);
        return;
      }
      const expiresAt = Date.parse(signed.expires_at);
      setSource({ url: signed.url, expiresAt: Number.isFinite(expiresAt) ? expiresAt : 0, autoplay });
    } catch (caught) {
      setSource(null);
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function canRenew(): boolean {
    return Date.now() - lastRefresh.current >= MIN_REFRESH_INTERVAL_MS;
  }

  // The URL stopped working (expired mid-playback, storage hiccup): sign a new one, keep the position.
  function onError(event: SyntheticEvent<HTMLVideoElement>) {
    const element = event.currentTarget;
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
    const element = event.currentTarget;
    const expiring = source !== null && source.expiresAt > 0 && Date.now() >= source.expiresAt - EXPIRY_MARGIN_MS;
    if (!expiring || !canRenew()) {
      return;
    }
    element.pause();
    setResume({ at: element.currentTime, playing: true });
    void load(false);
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
            <img src={poster} alt="" className="aspect-video w-full rounded-lg bg-black object-contain" />
          ) : null}
          <button type="button" className={buttonClass.primary} onClick={() => void load(true)} disabled={busy}>
            {busy ? 'Memuat…' : playLabel}
          </button>
        </div>
      ) : (
        <video
          key={source.url}
          src={source.url}
          poster={poster}
          controls
          autoPlay={source.autoplay}
          playsInline
          preload="metadata"
          className="aspect-video w-full rounded-lg bg-black"
          data-testid={testId}
          onError={onError}
          onPlay={onPlay}
          onLoadedMetadata={onLoadedMetadata}
        />
      )}
      {failed ? <ErrorBanner message="Video tidak dapat diputar. Coba lagi beberapa saat lagi." /> : null}
      {error ? <ErrorBanner message={describeError(error)} /> : null}
    </div>
  );
}
