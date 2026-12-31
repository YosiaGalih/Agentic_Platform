'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useMemo } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { canGenerateVideos, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { StockVideoItem } from '@/lib/types';
import { describeVideoError, FORMAT_LABELS, PURPOSE_LABELS, VERSION_STATUS_LABELS, VERSION_STATUS_TONES } from '@/lib/videoFormat';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../../ui';
import { StockUnitSelect, useStockUnit } from '../StockUnit';
import { VideoForm } from './VideoForm';

const DESCRIPTION =
  'Tulis naskah, AI menggambarnya menjadi video animasi. Kalau ada yang kurang, tulis perbaikannya dan versi baru dibuat dari situ.';

function VideoRow({ video }: { video: StockVideoItem }) {
  return (
    <li data-testid="video-row" data-video-id={video.id}>
      <Link
        href={`/stock/videos/${video.id}`}
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:border-violet-400/40 hover:bg-white/5"
      >
        <div className="min-w-0">
          <p className="truncate font-medium text-white">{video.title === null ? 'Judul menyusul' : visibleText(video.title)}</p>
          <p className="mt-1 text-xs text-slate-400">
            {label(PURPOSE_LABELS, video.purpose)} · {label(FORMAT_LABELS, video.format)} · versi {video.latest.number} ·{' '}
            {visibleText(video.created_by.display_name)}, {formatDateTime(video.created_at)}
          </p>
        </div>
        <Chip tone={tone(VERSION_STATUS_TONES, video.latest.status)}>{label(VERSION_STATUS_LABELS, video.latest.status)}</Chip>
      </Link>
    </li>
  );
}

/** Automatic video of a stock unit: a script to start from, and every video made so far. */
export function VideoDesk() {
  const me = useMe();
  const router = useRouter();
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRead);
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, limit: 20 }), [unitId]);
  const list = usePaginatedList<StockVideoItem>(unitId ? '/api/v1/stock/videos' : null, query);

  if (!unitId) {
    return (
      <>
        <PageHeader title="Video Otomatis" />
        <Forbidden message="Anda belum memiliki akses Stock Video di unit bisnis mana pun." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Video Otomatis"
        description={DESCRIPTION}
        actions={<StockUnitSelect id="video-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {canGenerateVideos(me, unitId) ? (
        <Panel title="Video baru" titleId="video-new-heading">
          <VideoForm key={unitId} businessUnitId={unitId} onStarted={(video) => router.push(`/stock/videos/${video.id}`)} />
        </Panel>
      ) : null}
      <Panel title="Video yang sudah dibuat" titleId="video-list-heading">
        {list.loading ? (
          <LoadingState label="Memuat video…" />
        ) : list.error ? (
          <ErrorBanner message={describeVideoError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>Belum ada video otomatis.</EmptyState>
        ) : (
          <>
            <ul className="space-y-2" data-testid="video-list">
              {list.items.map((video) => (
                <VideoRow key={video.id} video={video} />
              ))}
            </ul>
            {list.loadMoreError ? <ErrorBanner message={describeVideoError(list.loadMoreError)} /> : null}
            {list.nextCursor ? (
              <div className="mt-4 flex justify-center">
                <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
                  {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
                </button>
              </div>
            ) : null}
          </>
        )}
      </Panel>
    </div>
  );
}
