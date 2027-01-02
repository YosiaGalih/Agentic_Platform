'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import type { StockVideo, StockVideoVersion } from '@/lib/types';
import { describeVideoError, pageIsBehind } from '@/lib/videoFormat';

import { buttonClass, ErrorBanner } from '../../ui';

/** A version whose file was removed to save room: its scenes are kept, so it can be drawn again for nothing. */
export function RemovedFile({
  video,
  version,
  mayAct,
  onChanged,
}: {
  video: StockVideo;
  version: StockVideoVersion;
  mayAct: boolean;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function redraw() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<StockVideo>(`/api/v1/stock/video-versions/${version.id}/redraw`);
      onChanged();
    } catch (caught) {
      setError(caught);
      if (pageIsBehind(caught)) {
        onChanged();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 rounded-lg border border-white/10 bg-slate-950/40 px-4 py-3 text-sm text-slate-300">
      <p>File versi ini sudah dihapus untuk menghemat tempat. Adegannya masih tersimpan, jadi videonya bisa digambar ulang tanpa biaya AI.</p>
      {video.status === 'FINAL' ? <p>Videonya sudah final. Buka lagi videonya dulu kalau versi ini mau digambar ulang.</p> : null}
      {error ? <ErrorBanner message={describeVideoError(error)} /> : null}
      {mayAct && version.can_redraw ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void redraw()} disabled={busy}>
          {busy ? 'Memulai…' : 'Gambar ulang (gratis)'}
        </button>
      ) : null}
    </div>
  );
}
