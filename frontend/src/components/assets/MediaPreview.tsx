'use client';

import { useRef, useState, type SyntheticEvent } from 'react';

import { api } from '@/lib/api';
import type { Asset, SignedUrl } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { buttonClass, ErrorBanner } from '../ui';
import { AssetThumbnail } from './AssetThumbnail';
import { describeAssetError } from './assetErrors';

/** A preview URL lives 5 minutes; a player that fails sooner than this after a refresh is really broken. */
const MIN_REFRESH_INTERVAL_MS = 60_000;

/**
 * Plays an asset: a video from its preview derivative (any reader), audio from its original file (needs
 * `assets.download_original`; each URL is audited and counted), an image as its thumbnail. URLs are
 * requested on demand, so they do not expire while the page sits open.
 */
export function MediaPreview({ asset, canPlayOriginal }: { asset: Asset; canPlayOriginal: boolean }) {
  const [source, setSource] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [playbackFailed, setPlaybackFailed] = useState(false);
  const resumeAt = useRef(0);
  const lastRefresh = useRef(0);

  if (asset.kind === 'RENDER_OUTPUT') {
    return <p className="text-sm text-slate-400">Hasil render diputar dari proyek kreatifnya.</p>;
  }
  if (asset.status !== 'READY' || asset.kind === 'IMAGE') {
    return <AssetThumbnail asset={asset} className="max-h-[28rem]" />;
  }
  const video = asset.kind === 'VIDEO';
  if (!video && !canPlayOriginal) {
    return (
      <div className="space-y-3">
        <AssetThumbnail asset={asset} />
        <p className="text-sm text-slate-400">Audio diputar dari file aslinya; Anda memerlukan izin unduh file asli.</p>
      </div>
    );
  }

  async function signedSource(): Promise<string | null> {
    const signed = video
      ? await api.get<SignedUrl>(`/api/v1/assets/${asset.id}/preview-url`, { variant: 'preview' })
      : await api.post<SignedUrl>(`/api/v1/assets/${asset.id}/original-url`, { purpose: 'PLAY' });
    return isSameOrigin(signed.url) ? signed.url : null;
  }

  async function play() {
    setBusy(true);
    setError(undefined);
    setPlaybackFailed(false);
    try {
      lastRefresh.current = Date.now();
      const url = await signedSource();
      setSource(url);
      setPlaybackFailed(url === null);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  // A long recording can outlive its URL: sign a new one and continue where playback stopped.
  async function recover(event: SyntheticEvent<HTMLMediaElement>) {
    const position = event.currentTarget.currentTime;
    if (Date.now() - lastRefresh.current < MIN_REFRESH_INTERVAL_MS) {
      setSource(null);
      setPlaybackFailed(true);
      return;
    }
    resumeAt.current = position;
    await play();
  }

  function resume(event: SyntheticEvent<HTMLMediaElement>) {
    if (resumeAt.current > 0) {
      event.currentTarget.currentTime = resumeAt.current;
      resumeAt.current = 0;
    }
  }

  const poster = asset.thumbnail && isSameOrigin(asset.thumbnail.url) ? asset.thumbnail.url : undefined;
  return (
    <div className="space-y-3">
      {source === null ? (
        <>
          {video ? <AssetThumbnail asset={asset} /> : null}
          <button type="button" className={buttonClass.primary} onClick={() => void play()} disabled={busy}>
            {busy ? 'Memuat…' : video ? 'Putar pratinjau' : 'Putar audio'}
          </button>
          {video ? null : <p className="text-xs text-slate-500">Memutar audio memakai file asli dan tercatat di audit log.</p>}
        </>
      ) : video ? (
        <video
          key={source}
          src={source}
          poster={poster}
          controls
          autoPlay
          playsInline
          preload="metadata"
          className="aspect-video w-full rounded-lg bg-black"
          data-testid="asset-preview"
          onError={(event) => void recover(event)}
          onLoadedMetadata={resume}
        />
      ) : (
        <audio
          key={source}
          src={source}
          controls
          autoPlay
          preload="metadata"
          className="w-full"
          data-testid="asset-preview"
          onError={(event) => void recover(event)}
          onLoadedMetadata={resume}
        />
      )}
      {playbackFailed ? <ErrorBanner message="Pratinjau tidak dapat diputar. Coba lagi beberapa saat lagi." /> : null}
      {error ? <ErrorBanner message={describeAssetError(error)} /> : null}
    </div>
  );
}
