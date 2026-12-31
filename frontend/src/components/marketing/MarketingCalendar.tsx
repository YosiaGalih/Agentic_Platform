'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { jakartaToday } from '@/lib/clientFormat';
import { shiftDate } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { describePostError, mondayOf, POST_LIST_EMPTY, POST_LIST_LABELS } from '@/lib/marketingFormat';
import { publishingUnitsWith } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import { POST_LISTS, type PostCalendar, type PostListName, type PostRow as Row } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { AskAi, canAskAi } from './AskAi';
import { PostRow } from './PostRow';
import { PublishingUnitSelect, usePublishingUnit } from './PublishingUnit';
import { WeekCalendar } from './WeekCalendar';

function PostList({ unitId, which }: { unitId: string | null; which: PostListName }) {
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, view: which, limit: 50 }), [unitId, which]);
  const list = usePaginatedList<Row>('/api/v1/marketing/posts', query);
  if (list.loading) {
    return <LoadingState label="Memuat kiriman…" />;
  }
  if (list.error) {
    return <ErrorBanner message={describePostError(list.error)} />;
  }
  if (list.items.length === 0) {
    return <EmptyState>{POST_LIST_EMPTY[which]}</EmptyState>;
  }
  return (
    <div className="space-y-3">
      <ul className="space-y-2">
        {list.items.map((post) => (
          <PostRow key={post.id} post={post} />
        ))}
      </ul>
      {list.loadMoreError ? <ErrorBanner message={describePostError(list.loadMoreError)} /> : null}
      {list.nextCursor ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
          {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
        </button>
      ) : null}
    </div>
  );
}

/** What goes online when: a week at a time, or as a list (docs/phase-8/DESIGN.md section 4). */
export function MarketingCalendar({ view: first, unit }: { view?: PostListName; unit?: string }) {
  const me = useMe();
  const { units, unitId, setUnitId } = usePublishingUnit(unit);
  const [view, setView] = useState<'WEEK' | PostListName>(first ?? 'WEEK');
  const [asking, setAsking] = useState(false);
  const [monday, setMonday] = useState(() => mondayOf(jakartaToday()));
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, from: monday, to: shiftDate(monday, 6) }), [unitId, monday]);
  const calendar = useApiResource<PostCalendar>(units.length > 0 ? '/api/v1/marketing/calendar' : null, query, { keepPreviousData: true });

  if (units.length === 0) {
    return (
      <>
        <PageHeader title="Kalender konten" />
        <Forbidden message="Anda belum memiliki akses kalender konten di unit bisnis mana pun." />
      </>
    );
  }
  const writable = publishingUnitsWith(me, 'edit').filter((unit) => unitId === null || unit.id === unitId);
  const askUnit = writable.find((unit) => canAskAi(me, unit.id)); // only the coffee shop has `marketing.edit`
  const newPostHref = (day?: string) => {
    const search = new URLSearchParams();
    if (unitId !== null) search.set('unit', unitId);
    if (day !== undefined) search.set('day', day);
    return `/marketing/posts/new${search.size > 0 ? `?${search.toString()}` : ''}`;
  };
  const { missed = 0, undated = 0 } = calendar.data ?? {};

  return (
    <div className="space-y-6">
      <PageHeader
        title="Kalender konten"
        description="Rencana kiriman ke Instagram, TikTok, dan Facebook. Jamnya hanya pengingat: yang mengunggah tetap orang."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <PublishingUnitSelect units={units} unitId={unitId} onChange={setUnitId} />
            {askUnit && !asking ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setAsking(true)}>
                Minta AI
              </button>
            ) : null}
            {writable.length > 0 ? (
              <Link href={newPostHref()} className={buttonClass.primary}>
                Kiriman baru
              </Link>
            ) : null}
          </div>
        }
      />
      {askUnit && asking ? <AskAi unitId={askUnit.id} onCancel={() => setAsking(false)} /> : null}
      <Panel
        title={view === 'WEEK' ? 'Rencana' : POST_LIST_LABELS[view]}
        titleId="marketing-calendar-heading"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {missed > 0 && view !== 'MISSED' ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setView('MISSED')}>
                {missed} terlewat
              </button>
            ) : null}
            {undated > 0 && view !== 'UNDATED' ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setView('UNDATED')}>
                {undated} belum ada tanggal
              </button>
            ) : null}
            <label htmlFor="marketing-view" className="sr-only">
              Tampilkan
            </label>
            <select id="marketing-view" className={`${inputClass} w-56`} value={view} onChange={(event) => setView(event.target.value as 'WEEK' | PostListName)}>
              <option value="WEEK">Kalender per minggu</option>
              {POST_LISTS.map((key) => (
                <option key={key} value={key}>
                  {POST_LIST_LABELS[key]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {view === 'WEEK' ? (
          <WeekCalendar monday={monday} calendar={calendar.data} error={calendar.error} onMonday={setMonday} newPostHref={writable.length > 0 ? newPostHref : null} />
        ) : (
          <PostList key={view} unitId={unitId} which={view} />
        )}
      </Panel>
    </div>
  );
}
