'use client';

import { useEffect, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { visibleText } from '@/lib/safeText';
import type { StockVideo, StockVideoVersion } from '@/lib/types';
import { describeVideoError, elapsedText, pageIsBehind, progressText } from '@/lib/videoFormat';

import { buttonClass, ErrorBanner } from '../../ui';
import { RaiseLimit } from './RaiseLimit';

type Command = 'cancel' | 'retry';

/**
 * A version that is being made or that stopped: how far it is, and what a person who may spend can do about it.
 * Stopping cannot be undone and the money is gone, so it asks once more.
 */
export function VersionProgress({
  video,
  version,
  asOf,
  mayAct,
  mayRaise,
  onChanged,
}: {
  video: StockVideo;
  version: StockVideoVersion;
  /** When this state was read. */
  asOf: number | undefined;
  mayAct: boolean;
  /** Only the Owner lets a video cost more than the limit per video. */
  mayRaise: boolean;
  onChanged: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const keepGoing = useRef<HTMLButtonElement>(null);
  const stop = useRef<HTMLButtonElement>(null);
  const asked = useRef(false);
  const failed = version.status === 'FAILED';
  // Only a finished version is drawn again: stopping that leaves it as it was, and nothing was paid.
  const redrawing = version.file_removed;
  const drawing = version.status === 'STILLS' || version.status === 'DRAWING'; // our own program, not the AI
  const written = version.scenes.filter((scene) => scene.state === 'WRITTEN').length;

  // The question replaces its button, so focus goes with it: to the safe answer, and back.
  useEffect(() => {
    if (asking) {
      asked.current = true;
      keepGoing.current?.focus();
    } else if (asked.current) {
      stop.current?.focus();
    }
  }, [asking]);

  async function act(command: Command) {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<StockVideo>(`/api/v1/stock/video-versions/${version.id}/${command}`);
      onChanged();
    } catch (caught) {
      setError(caught);
      if (pageIsBehind(caught)) {
        onChanged();
      }
    } finally {
      setBusy(false);
      setAsking(false);
    }
  }

  return (
    <div className="space-y-3">
      {failed ? (
        <div role="alert" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
          <p>{visibleText(version.failure_message ?? version.failure_code ?? 'Versi ini berhenti.')}</p>
          {written > 0 && version.can_retry ? (
            <p className="mt-1 text-amber-100/80">
              {written} dari {version.scenes.length} adegan sudah selesai dan tidak dibayar lagi.
            </p>
          ) : null}
        </div>
      ) : (
        <div data-testid="video-progress" role="status" className="rounded-lg border border-sky-400/30 bg-sky-500/10 px-4 py-3 text-sm text-sky-100">
          <p>{progressText(version)}</p>
          <p className="mt-1 text-xs text-sky-100/80">
            {asOf !== undefined && !redrawing ? `Berjalan ${elapsedText(version.created_at, asOf)}. ` : ''}Halaman ini memperbarui sendiri dan boleh ditutup; pembuatannya tetap berjalan.
          </p>
        </div>
      )}
      {video.ai_paused && video.status === 'WORKING' && !drawing ? (
        <p role="alert" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
          AI sedang dijeda oleh Owner atau Administrator. Video ini berlanjut sendiri setelah AI dinyalakan lagi.
        </p>
      ) : null}
      {error ? <ErrorBanner message={describeVideoError(error)} /> : null}
      {version.can_retry && version.may_reach_usd !== null ? (
        mayRaise ? (
          <RaiseLimit version={version} onChanged={onChanged} />
        ) : null
      ) : mayAct && version.can_retry ? (
        <button type="button" className={buttonClass.primary} onClick={() => void act('retry')} disabled={busy}>
          {busy ? 'Melanjutkan…' : 'Coba lagi'}
        </button>
      ) : null}
      {mayAct && version.can_cancel && !asking ? (
        <button ref={stop} type="button" className={buttonClass.secondary} onClick={() => setAsking(true)}>
          Batalkan
        </button>
      ) : null}
      {asking ? (
        <div role="group" aria-labelledby="cancel-question" className="space-y-2 rounded-lg border border-rose-400/30 bg-rose-500/10 p-3">
          <p id="cancel-question" className="text-sm text-rose-100">
            {redrawing
              ? 'Berhenti menggambar ulang? Versinya tetap ada dan bisa digambar ulang kapan saja.'
              : 'Batalkan versi ini? Biaya yang sudah terpakai tidak kembali, dan versi yang dibatalkan tidak bisa dilanjutkan.'}
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={buttonClass.danger} onClick={() => void act('cancel')} disabled={busy}>
              {busy ? 'Membatalkan…' : 'Ya, batalkan'}
            </button>
            <button ref={keepGoing} type="button" className={buttonClass.secondary} onClick={() => setAsking(false)} disabled={busy}>
              Teruskan
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
