'use client';

import Link from 'next/link';

import { describeApiError } from '@/lib/api';
import { eventDetail, eventLabel, trustLabel, trustTone } from '@/lib/agentFormat';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import type { ActivityItem, Page } from '@/lib/types';

import { Chip, EmptyState, ErrorBanner, LoadingState, UpdatedStamp } from '../ui';

const POLL_MS = 5_000;

/**
 * The newest run events of the units the user may see (stored events, newest first), refreshed about
 * every five seconds. Nothing is shown that did not happen: an empty office says so.
 */
export function ActivityFeed({ businessUnitId, limit = 12 }: { businessUnitId?: string; limit?: number }) {
  const feed = usePolledResource<Page<ActivityItem>>(
    '/api/v1/office/activity',
    { business_unit_id: businessUnitId, limit },
    POLL_MS,
  );

  if (feed.loading) {
    return <LoadingState label="Memuat aktivitas…" />;
  }
  if (!feed.data) {
    return <ErrorBanner message={describeApiError(feed.error)} />;
  }
  return (
    <div className="space-y-3">
      {feed.data.items.length === 0 ? (
        <EmptyState>Belum ada aktivitas agent.</EmptyState>
      ) : (
        <ol className="divide-y divide-white/5" data-testid="activity-feed">
          {feed.data.items.map((item) => {
            const detail = eventDetail(item.event_type, item.payload);
            return (
              <li key={item.seq} className="flex flex-wrap items-start justify-between gap-2 py-2" data-testid="activity-item">
                <div className="min-w-0">
                  <p className="text-sm text-white">
                    <span className="font-medium">{eventLabel(item.event_type)}</span>
                    {detail ? <span className="text-slate-300"> · {detail}</span> : null}
                  </p>
                  <p className="truncate text-xs text-slate-400">
                    <Link href={`/agents/runs/${item.run_id}`} className="underline underline-offset-2 hover:text-white">
                      {visibleText(item.task_title)}
                    </Link>{' '}
                    · {formatDateTime(item.created_at)}
                  </p>
                </div>
                <Chip tone={trustTone(item.trust_level)}>{trustLabel(item.trust_level)}</Chip>
              </li>
            );
          })}
        </ol>
      )}
      <UpdatedStamp updatedAt={feed.updatedAt} error={feed.error} />
    </div>
  );
}
