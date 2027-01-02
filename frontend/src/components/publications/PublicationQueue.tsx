'use client';

import { useMemo, useState } from 'react';

import { usePaginatedList } from '@/lib/hooks';
import { canApprovePublications } from '@/lib/permissions';
import { describePublicationError, PUBLICATION_STATUS_LABELS } from '@/lib/publicationFormat';
import { useMe } from '@/lib/session';
import { PUBLICATION_STATUSES, type Publication, type PublicationStatus } from '@/lib/types';

import { PublishingUnitSelect, usePublishingUnit } from '../marketing/PublishingUnit';
import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { PublicationRow } from './PublicationRow';

/** Every publication of the units a person reads, the last change first; who approves starts with what waits for them. */
export function PublicationQueue() {
  const me = useMe();
  const { units, unitId, setUnitId } = usePublishingUnit();
  const [chosen, setChosen] = useState<PublicationStatus | '' | null>(null);
  const approves = units.some((unit) => (unitId === null || unit.id === unitId) && canApprovePublications(me, unit.id));
  const status = chosen ?? (approves ? 'WAITING' : '');
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: status || undefined, limit: 50 }), [unitId, status]);
  const list = usePaginatedList<Publication>(units.length > 0 ? '/api/v1/publications' : null, query);

  if (units.length === 0) {
    return (
      <>
        <PageHeader title="Publikasi" />
        <Forbidden message="Anda belum memiliki akses publikasi di unit bisnis mana pun." />
      </>
    );
  }
  return (
    <div className="space-y-6">
      <PageHeader
        title="Publikasi"
        description="Yang akan atau sudah diunggah ke Instagram, TikTok, dan Facebook. Yang baru dimulai dari kiriman di kalender, atau dari halaman videonya."
        actions={<PublishingUnitSelect units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel
        title="Daftar"
        titleId="publication-queue-heading"
        actions={
          <>
            <label htmlFor="publication-filter" className="sr-only">
              Status publikasi
            </label>
            <select
              id="publication-filter"
              className={`${inputClass} w-56`}
              value={status}
              onChange={(event) => setChosen(event.target.value as PublicationStatus | '')}
            >
              <option value="">Semua status</option>
              {PUBLICATION_STATUSES.map((key) => (
                <option key={key} value={key}>
                  {PUBLICATION_STATUS_LABELS[key]}
                </option>
              ))}
            </select>
          </>
        }
      >
        {list.loading ? (
          <LoadingState label="Memuat publikasi…" />
        ) : list.error ? (
          <ErrorBanner message={describePublicationError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>{status === 'WAITING' ? 'Tidak ada yang menunggu persetujuan.' : 'Belum ada publikasi di sini.'}</EmptyState>
        ) : (
          <div className="space-y-3">
            <ul className="space-y-2">
              {list.items.map((publication) => (
                <PublicationRow key={publication.id} publication={publication} titled />
              ))}
            </ul>
            {list.loadMoreError ? <ErrorBanner message={describePublicationError(list.loadMoreError)} /> : null}
            {list.nextCursor ? (
              <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
                {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
              </button>
            ) : null}
          </div>
        )}
      </Panel>
    </div>
  );
}
