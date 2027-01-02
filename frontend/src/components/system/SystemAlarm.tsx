'use client';

import Link from 'next/link';

import { usePolledResource } from '@/lib/hooks';
import { HEALTH_PATH, HEALTH_POLL_MS, troubles } from '@/lib/systemFormat';
import type { SystemHealth } from '@/lib/types';

/**
 * A line on the home page, only while something is serious. What merely wants attention is on the page "Kesehatan Sistem"
 * and came as a notification: a line that is always there is read by nobody.
 */
export function SystemAlarm() {
  const { data } = usePolledResource<SystemHealth>(HEALTH_PATH, undefined, HEALTH_POLL_MS);
  const serious = data ? troubles(data, 'GAWAT') : [];
  if (serious.length === 0) {
    return null;
  }
  return (
    <div role="alert" className="rounded-lg border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100">
      <strong className="font-semibold">Sistem bermasalah:</strong> {serious.map((check) => check.title).join(', ')}.{' '}
      <Link href="/system" className="font-medium underline underline-offset-2 hover:text-white">
        Lihat Kesehatan Sistem
      </Link>
    </div>
  );
}
