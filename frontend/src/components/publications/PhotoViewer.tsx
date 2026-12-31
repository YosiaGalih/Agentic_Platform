'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { describePublicationError } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import type { PublicationDetail, SignedUrl } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { buttonClass, ErrorBanner } from '../ui';

const UNUSABLE = 'Fotonya tidak bisa ditampilkan. Coba lagi.';

/**
 * The photos as they will go online, one at a time. Each address the API gives out is counted and recorded, so a photo is
 * asked for when it is looked at, and only once.
 */
export function PhotoViewer({ publication }: { publication: PublicationDetail }) {
  const { files } = publication;
  const [shown, setShown] = useState<number | null>(null);
  const [urls, setUrls] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function show(index: number) {
    const file = files[index];
    if (!file) {
      return;
    }
    setShown(index);
    setError(null);
    if (urls[index] !== undefined) {
      return;
    }
    setBusy(true);
    try {
      const signed = await api.post<SignedUrl>(`/api/v1/publications/${publication.id}/file-url`, { purpose: 'PLAY', position: file.position });
      if (isSameOrigin(signed.url)) {
        setUrls((old) => ({ ...old, [index]: signed.url }));
      } else {
        setError(UNUSABLE);
      }
    } catch (caught) {
      setError(describePublicationError(caught));
    } finally {
      setBusy(false);
    }
  }

  function failed(index: number) {
    // An address lives five minutes; the next look asks for a new one.
    setUrls((old) => Object.fromEntries(Object.entries(old).filter(([key]) => Number(key) !== index)));
    setError(UNUSABLE);
  }

  if (shown === null) {
    return (
      <div className="flex aspect-square items-center justify-center rounded-lg bg-slate-950/70">
        <button type="button" className={buttonClass.secondary} onClick={() => void show(0)}>
          Lihat fotonya
        </button>
      </div>
    );
  }
  const file = files[shown];
  const url = urls[shown];
  const name = `Foto ${shown + 1} dari ${files.length}`;
  return (
    <div className="space-y-2" data-testid="photo-viewer">
      <div className="flex min-h-48 items-center justify-center overflow-hidden rounded-lg bg-slate-950/70">
        {url !== undefined && file ? (
          <>
            {/* A signed, short-lived storage URL: Next.js must not fetch, optimize or cache it. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={url} alt={`${name}: ${visibleText(file.title)}`} className="max-h-[60vh] w-full object-contain" onError={() => failed(shown)} />
          </>
        ) : busy ? (
          <p className="text-sm text-slate-400">Memuat foto…</p>
        ) : (
          <button type="button" className={buttonClass.secondary} onClick={() => void show(shown)}>
            Coba lagi
          </button>
        )}
      </div>
      {error !== null ? <ErrorBanner message={error} /> : null}
      <div className="flex items-center justify-between gap-2 text-xs text-slate-400">
        <button type="button" className={buttonClass.ghost} onClick={() => void show(shown - 1)} disabled={busy || shown === 0} aria-label="Foto sebelumnya">
          ‹ Sebelumnya
        </button>
        <span aria-live="polite">{name}</span>
        <button type="button" className={buttonClass.ghost} onClick={() => void show(shown + 1)} disabled={busy || shown === files.length - 1} aria-label="Foto berikutnya">
          Berikutnya ›
        </button>
      </div>
    </div>
  );
}
