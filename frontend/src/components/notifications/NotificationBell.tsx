'use client';

import Link from 'next/link';

import { usePolledResource } from '@/lib/hooks';
import type { NotificationSummary } from '@/lib/types';

import { buttonClass, cx } from '../ui';

const POLL_MS = 30_000;

function BellIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="currentColor">
      <path d="M10 2a5 5 0 0 0-5 5v2.6l-1.3 2.6A1 1 0 0 0 4.6 14h10.8a1 1 0 0 0 .9-1.8L15 9.6V7a5 5 0 0 0-5-5Zm0 16a2.5 2.5 0 0 1-2.4-2h4.8A2.5 2.5 0 0 1 10 18Z" />
    </svg>
  );
}

/**
 * Unread notifications and approvals waiting for the user, refreshed about every 30 seconds. The counts
 * come from the API; nothing is shown until the first answer arrives.
 */
export function NotificationBell() {
  const summary = usePolledResource<NotificationSummary>('/api/v1/notifications/summary', undefined, POLL_MS);
  const unread = summary.data?.unread_count ?? 0;
  const pending = summary.data?.pending_approvals ?? 0;
  const label = summary.data
    ? `Notifikasi: ${unread} belum dibaca, ${pending} approval menunggu keputusan Anda`
    : 'Notifikasi';

  return (
    <div className="flex items-center gap-2">
      {pending > 0 ? (
        <Link
          href="/approvals"
          className="rounded-full bg-amber-500/15 px-2 py-1 text-xs font-medium text-amber-200 ring-1 ring-inset ring-amber-400/30 hover:bg-amber-500/25"
          data-testid="pending-approvals"
        >
          {pending} approval menunggu
        </Link>
      ) : null}
      <Link
        href="/notifications"
        aria-label={label}
        title={label}
        className={cx(buttonClass.secondary, 'relative')}
        data-testid="notification-bell"
      >
        <BellIcon />
        {unread > 0 ? (
          <span
            data-testid="unread-count"
            className="rounded-full bg-amber-400 px-1.5 text-xs font-semibold leading-5 text-slate-950"
          >
            {unread > 99 ? '99+' : unread}
          </span>
        ) : null}
      </Link>
    </div>
  );
}
