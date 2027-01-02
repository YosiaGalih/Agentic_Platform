'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api } from '@/lib/api';
import { label, RIGHTS_STATUS_LABELS, RIGHTS_STATUS_TONES, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { hasInBu, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Asset, StockVideo, StockVideoFinal } from '@/lib/types';
import { describeVideoError, pageIsBehind } from '@/lib/videoFormat';

import { describeAssetError } from '../../assets/assetErrors';
import { DownloadOriginal } from '../../assets/DownloadOriginal';
import { MediaPreview } from '../../assets/MediaPreview';
import { RightsPanel } from '../../assets/RightsPanel';
import { PublishPanel } from '../../publications/PublishPanel';
import { buttonClass, Chip, ErrorBanner, LoadingState, Panel } from '../../ui';
import { MakeStockItem } from '../MakeStockItem';

/** What it is made of, in one line. */
function FinalFacts({ final }: { final: StockVideoFinal }) {
  return (
    <p className="text-sm text-slate-300">
      Versi {final.version_number} ·{' '}
      {final.music_title === null ? 'tanpa musik' : <>musik: {visibleText(final.music_title)}</>} · diminta{' '}
      {visibleText(final.requested_by.display_name)}
      {final.finished_at ? `, selesai ${formatDateTime(final.finished_at)}` : ''}
    </p>
  );
}

/** From a clip for marketplaces to its stock item: the one it has, or the way to make it. */
function StockStep({ video, final }: { video: StockVideo; final: StockVideoFinal }) {
  if (video.purpose !== 'STOCK') {
    return null;
  }
  if (final.stock_item_id !== null) {
    return (
      <Link href={`/stock/items/${final.stock_item_id}`} className={buttonClass.secondary}>
        Buka item stock
      </Link>
    );
  }
  if (final.simulated) {
    return <p className="text-sm text-violet-200">Video simulasi tidak bisa dijadikan item stock.</p>;
  }
  return final.asset_version_id === null ? null : (
    <MakeStockItem assetVersionId={final.asset_version_id} businessUnitId={video.business_unit_id} />
  );
}

/** The newest file: watch, download, confirm the right to use it, and sell it when it was made for that. */
function FinalFile({ video, final, assetId, onChanged }: { video: StockVideo; final: StockVideoFinal; assetId: string; onChanged: () => void }) {
  const me = useMe();
  const unit = video.business_unit_id;
  const mayRead = hasInBu(me, PERMISSIONS.assetsRead, unit);
  const mayDownload = hasInBu(me, PERMISSIONS.assetsDownloadOriginal, unit);
  const asset = useApiResource<Asset>(mayRead ? `/api/v1/assets/${assetId}` : null, undefined, { keepPreviousData: true });

  if (!mayRead) {
    return <p className="text-sm text-slate-400">File finalnya ada di Aset. Membukanya membutuhkan izin membaca aset di unit ini.</p>;
  }
  if (!asset.data) {
    return asset.error ? <ErrorBanner message={describeAssetError(asset.error)} /> : <LoadingState label="Memuat file final…" />;
  }
  if (final.archived) {
    return (
      <p className="text-sm text-slate-300">
        File finalnya sudah diarsipkan.{' '}
        <Link href={`/assets/${assetId}`} className="underline underline-offset-2 hover:text-white">
          Lihat di Aset
        </Link>
      </p>
    );
  }
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
      <MediaPreview asset={asset.data} canPlayOriginal={mayDownload} />
      <div className="space-y-4">
        {mayDownload ? <DownloadOriginal assetId={assetId} label="Unduh video final" primary /> : null}
        <div className="flex flex-wrap items-start gap-3">
          <StockStep video={video} final={final} />
          <Link href={`/assets/${assetId}`} className={buttonClass.ghost}>
            Buka di Aset
          </Link>
        </div>
        <RightsPanel
          asset={asset.data}
          onSaved={() => {
            asset.reload();
            onChanged();
          }}
        />
        <PublishPanel key={asset.data.version} assetId={assetId} businessUnitId={unit} />
      </div>
    </div>
  );
}

function EarlierFinals({ finals }: { finals: StockVideoFinal[] }) {
  return finals.length === 0 ? null : (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold text-white">File final sebelumnya</h3>
      <ul className="space-y-2">
        {finals.map((final) => (
          <li
            key={final.id}
            data-testid="earlier-final"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/10 bg-slate-950/40 px-3 py-2"
          >
            <FinalFacts final={final} />
            <span className="flex items-center gap-2">
              {final.rights_status ? (
                <Chip tone={tone(RIGHTS_STATUS_TONES, final.rights_status)}>Hak pakai: {label(RIGHTS_STATUS_LABELS, final.rights_status)}</Chip>
              ) : null}
              {final.asset_id ? (
                <Link href={`/assets/${final.asset_id}`} className="text-sm text-violet-200 underline underline-offset-2 hover:text-white">
                  Buka di Aset
                </Link>
              ) : null}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The final file of a video: being made, failed, or there; and the files that were final before. */
export function FinalPanel({ video, mayAct, onChanged }: { video: StockVideo; mayAct: boolean; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [newest] = video.finals;
  if (newest === undefined) {
    return null;
  }
  const done = video.finals.filter((final) => final.status === 'DONE');
  const isFinal = video.status === 'FINAL';
  const [current] = isFinal ? done : [];

  async function reopen() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<StockVideo>(`/api/v1/stock/videos/${video.id}/reopen`);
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
    <Panel
      title="Video final"
      titleId="video-final-heading"
      data-testid="video-final"
      actions={
        mayAct && video.can_reopen ? (
          <button type="button" className={buttonClass.secondary} onClick={() => void reopen()} disabled={busy}>
            {busy ? 'Membuka…' : 'Buka lagi untuk diperbaiki'}
          </button>
        ) : null
      }
    >
      <div className="space-y-4">
        {newest.status === 'WORKING' ? (
          <div role="status" className="rounded-lg border border-sky-400/30 bg-sky-500/10 px-4 py-3 text-sm text-sky-100">
            <p>Menyiapkan file final dari versi {newest.version_number}…</p>
            <p className="mt-1 text-xs text-sky-100/80">Halaman ini memperbarui sendiri dan boleh ditutup.</p>
          </div>
        ) : null}
        {newest.status === 'FAILED' ? (
          <div role="alert" className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100">
            <p>File final dari versi {newest.version_number} belum jadi. {visibleText(newest.failure_message ?? newest.failure_code ?? '')}</p>
          </div>
        ) : null}
        {error ? <ErrorBanner message={describeVideoError(error)} /> : null}
        {current !== undefined && current.asset_id !== null ? (
          <>
            <FinalFacts final={current} />
            <FinalFile key={current.id} video={video} final={current} assetId={current.asset_id} onChanged={onChanged} />
          </>
        ) : null}
        <EarlierFinals finals={done.filter((final) => final !== current)} />
      </div>
    </Panel>
  );
}
