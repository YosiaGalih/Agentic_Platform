'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api, describeApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { businessUnitName } from '@/lib/permissions';
import { internalHref, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { AppNotification, MarkedCount } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';

const KIND_LABELS: Record<string, string> = {
  APPROVAL_REQUESTED: 'Approval diminta',
  APPROVAL_DECIDED: 'Approval diputuskan',
  RUN_COMPLETED: 'Run selesai',
  RUN_FAILED: 'Run gagal',
  ASSET_READY: 'Aset siap',
  ASSET_REJECTED: 'Upload ditolak',
  ASSET_QUARANTINED: 'Upload dikarantina',
  RENDER_SUCCEEDED: 'Render selesai',
  RENDER_FAILED: 'Render gagal',
  AUTOMATION_RESULT: 'Hasil otomatisasi',
  AUTOMATION_SUSPENDED: 'Otomatisasi perlu dilihat',
  INSIGHTS_DAILY: 'Rekomendasi pagi',
  BUDGET_WARNING: 'Budget AI',
  VIDEO_READY: 'Video siap',
  VIDEO_FAILED: 'Video gagal',
  PUBLICATION_UPDATE: 'Publikasi',
  KNOWLEDGE_UPDATE: 'Knowledge Base',
  SYSTEM_HEALTH: 'Kesehatan sistem',
};

/** The signed-in user's own in-app notifications (the API never returns anyone else's). */
export function NotificationsView() {
  const me = useMe();
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [readIds, setReadIds] = useState<ReadonlySet<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const list = usePaginatedList<AppNotification>('/api/v1/notifications', {
    unread_only: unreadOnly ? 'true' : undefined,
    limit: 20,
  });

  async function markRead(notification: AppNotification) {
    setError(undefined);
    try {
      await api.post<AppNotification>(`/api/v1/notifications/${notification.id}/read`);
      setReadIds((previous) => new Set(previous).add(notification.id));
    } catch (caught) {
      setError(caught);
    }
  }

  async function markAllRead() {
    setError(undefined);
    try {
      const result = await api.post<MarkedCount>('/api/v1/notifications/read-all');
      setNotice(`${result.marked} notifikasi ditandai sudah dibaca.`);
      setReadIds(new Set());
      list.reload();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Notifikasi" description="Permintaan approval, hasil run agent dan otomatisasi, dan hasil upload yang ditujukan kepada Anda." />
      <Panel
        title="Kotak masuk"
        titleId="notifications-heading"
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input type="checkbox" checked={unreadOnly} onChange={(event) => setUnreadOnly(event.target.checked)} />
              Hanya yang belum dibaca
            </label>
            <button type="button" className={buttonClass.secondary} onClick={() => void markAllRead()}>
              Tandai semua sudah dibaca
            </button>
          </div>
        }
      >
        <div className="space-y-3">
          {notice ? <SuccessBanner message={notice} /> : null}
          {error ? <ErrorBanner message={describeApiError(error)} /> : null}
          {list.loading ? (
            <LoadingState label="Memuat notifikasi…" />
          ) : list.error ? (
            <ErrorBanner message={describeApiError(list.error)} />
          ) : list.items.length === 0 ? (
            <EmptyState>Tidak ada notifikasi.</EmptyState>
          ) : (
            <ul className="divide-y divide-white/5" data-testid="notification-rows">
              {list.items.map((notification) => {
                const read = Boolean(notification.read_at) || readIds.has(notification.id);
                const href = internalHref(notification.link_path);
                const title = visibleText(notification.title);
                return (
                  <li
                    key={notification.id}
                    className="flex flex-wrap items-start justify-between gap-3 py-3"
                    data-testid="notification-row"
                    data-read={read ? 'true' : 'false'}
                  >
                    <div className="min-w-0">
                      <p className="flex flex-wrap items-center gap-2 text-sm">
                        {read ? null : <Chip tone="warning">Baru</Chip>}
                        <span className="text-xs text-slate-400">{KIND_LABELS[notification.kind] ?? notification.kind}</span>
                      </p>
                      {href ? (
                        <Link
                          href={href}
                          className="font-medium text-white underline-offset-2 hover:underline"
                          onClick={() => {
                            if (!read) void markRead(notification);
                          }}
                        >
                          {title}
                        </Link>
                      ) : (
                        <p className="font-medium text-white">{title}</p>
                      )}
                      {notification.body ? <p className="text-sm text-slate-300">{visibleText(notification.body)}</p> : null}
                      <p className="text-xs text-slate-500">
                        {businessUnitName(me, notification.business_unit_id)} · {formatDateTime(notification.created_at)}
                      </p>
                    </div>
                    {read ? null : (
                      <button type="button" className={buttonClass.ghost} onClick={() => void markRead(notification)}>
                        Tandai dibaca
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {list.loadMoreError ? <ErrorBanner message={describeApiError(list.loadMoreError)} /> : null}
          {list.nextCursor ? (
            <div className="flex justify-center">
              <button
                type="button"
                className={buttonClass.secondary}
                onClick={() => void list.loadMore()}
                disabled={list.loadingMore}
              >
                {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
              </button>
            </div>
          ) : null}
        </div>
      </Panel>
    </div>
  );
}
