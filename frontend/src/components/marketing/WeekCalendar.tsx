'use client';

import Link from 'next/link';

import { formatDate, jakartaToday } from '@/lib/clientFormat';
import { dayName, describePostError, plannedDay, plannedTime, weekOf } from '@/lib/marketingFormat';
import { socialPlatformLabel } from '@/lib/publicationFormat';
import { shiftDate } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import type { PostCalendar, PostRow } from '@/lib/types';

import { buttonClass, cx, ErrorBanner, LoadingState } from '../ui';
import { PostChips, postPath } from './PostRow';

function PostCard({ post }: { post: PostRow }) {
  return (
    <Link href={postPath(post.id)} className="block space-y-1 rounded-lg border border-white/10 bg-slate-950/50 p-2 hover:bg-white/5">
      <span className="block text-xs text-slate-400">
        {post.planned_at === null ? '' : plannedTime(post.planned_at)}
        {post.platform === null ? '' : ` · ${socialPlatformLabel(post.platform)}`}
      </span>
      <span className="block break-words text-sm font-medium text-white">{visibleText(post.title)}</span>
      <PostChips post={post} />
    </Link>
  );
}

/** Seven days side by side, on a phone below each other. Nothing here goes online by itself: an hour is a reminder. */
export function WeekCalendar({
  monday,
  calendar,
  error,
  onMonday,
  newPostHref,
}: {
  monday: string;
  calendar: PostCalendar | undefined;
  error: unknown;
  onMonday: (monday: string) => void;
  /** Where a new post for that day is written; null for who may not write. */
  newPostHref: ((day: string) => string) | null;
}) {
  const days = weekOf(monday);
  const today = jakartaToday();
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm font-medium text-slate-100" aria-live="polite">
          {formatDate(days[0])} – {formatDate(days[6])}
        </p>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={buttonClass.secondary} onClick={() => onMonday(shiftDate(monday, -7))}>
            <span aria-hidden>‹</span> <span className="sr-only sm:not-sr-only">Minggu sebelumnya</span>
          </button>
          <button type="button" className={buttonClass.secondary} onClick={() => onMonday(weekOf(today)[0] ?? today)}>
            Minggu ini
          </button>
          <button type="button" className={buttonClass.secondary} onClick={() => onMonday(shiftDate(monday, 7))}>
            <span className="sr-only sm:not-sr-only">Minggu berikutnya</span> <span aria-hidden>›</span>
          </button>
        </div>
      </div>
      {error ? <ErrorBanner message={describePostError(error)} /> : null}
      {!calendar && !error ? <LoadingState label="Memuat kalender…" /> : null}
      {calendar?.truncated ? <p className="text-sm text-amber-200">Terlalu banyak kiriman di minggu ini; hanya sebagian yang tampil. Pakai daftar untuk melihat semuanya.</p> : null}
      <ul className="grid gap-3 lg:grid-cols-7">
        {days.map((day) => {
          const posts = (calendar?.items ?? []).filter((post) => post.planned_at !== null && plannedDay(post.planned_at) === day);
          const name = `${dayName(day)}, ${formatDate(day)}`;
          return (
            <li
              key={day}
              aria-label={day === today ? `${name}, hari ini` : name}
              className={cx('min-w-0 space-y-2 rounded-xl border p-3', day === today ? 'border-violet-400/60 bg-violet-500/10' : 'border-white/10 bg-slate-900/40')}
            >
              <div className="flex items-baseline justify-between gap-2">
                <p className="text-xs text-slate-400">
                  <span className="block font-semibold text-slate-100">{dayName(day)}</span>
                  {formatDate(day)}
                </p>
                {newPostHref ? (
                  <Link href={newPostHref(day)} aria-label={`Kiriman baru untuk ${name}`} className={buttonClass.ghost}>
                    +
                  </Link>
                ) : null}
              </div>
              {posts.map((post) => (
                <PostCard key={post.id} post={post} />
              ))}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
