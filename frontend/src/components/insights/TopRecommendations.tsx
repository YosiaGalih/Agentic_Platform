'use client';

import Link from 'next/link';

import { useApiResource } from '@/lib/hooks';
import { describeInsightError } from '@/lib/insightFormat';
import type { RecommendationList } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, LoadingState, Panel } from '../ui';
import { RECOMMENDATIONS_PATH, RecommendationRow } from './RecommendationList';

const SHOWN = 3;

/** The most urgent recommendations on the Owner's start page; putting one off happens on their own page. */
export function TopRecommendations() {
  const list = useApiResource<RecommendationList>(RECOMMENDATIONS_PATH);
  const items = list.data?.items;
  return (
    <Panel
      title={items ? `Perlu dikerjakan (${items.length})` : 'Perlu dikerjakan'}
      titleId="top-recommendations-heading"
      actions={
        <Link href="/insights" className={buttonClass.ghost}>
          Lihat semua
        </Link>
      }
    >
      {list.error ? (
        <ErrorBanner message={describeInsightError(list.error)} />
      ) : !items ? (
        <LoadingState label="Memuat rekomendasi…" />
      ) : items.length === 0 ? (
        <EmptyState>Tidak ada yang perlu dikerjakan saat ini.</EmptyState>
      ) : (
        <ul className="divide-y divide-white/5">
          {items.slice(0, SHOWN).map((item) => (
            <RecommendationRow key={`${item.rule}:${item.subject_id}`} item={item} />
          ))}
        </ul>
      )}
    </Panel>
  );
}
