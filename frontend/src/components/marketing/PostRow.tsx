import Link from 'next/link';

import { tone } from '@/lib/assetFormat';
import { plannedText, POST_STATE_TONES, postStateLabel } from '@/lib/marketingFormat';
import { socialPlatformLabel } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import type { PostRow as Row } from '@/lib/types';

import { StopChips } from '../publications/StopChips';
import { Chip } from '../ui';

export const postPath = (id: string) => `/marketing/posts/${id}`;

export function PostChips({ post }: { post: Pick<Row, 'state' | 'missed' | 'blocked' | 'needs_takedown'> }) {
  return (
    <span className="flex flex-wrap gap-1">
      <StopChips blocked={post.blocked} needsTakedown={post.needs_takedown} />
      {post.missed ? <Chip tone="danger">Terlewat</Chip> : null}
      <Chip tone={tone(POST_STATE_TONES, post.state)}>
        <span data-testid="post-state">{postStateLabel(post.state)}</span>
      </Chip>
    </span>
  );
}

/** "Instagram · @kopibukatutup", as far as it is known. */
export function postPlace(post: Pick<Row, 'platform' | 'account_name'>): string {
  return [post.platform === null ? 'Platform belum dipilih' : socialPlatformLabel(post.platform), post.account_name === null ? null : visibleText(post.account_name)]
    .filter(Boolean)
    .join(' · ');
}

/** One post in a list; in the calendar its day is said already (`PostCard`). `detail` is one more line; an idea says what it is. */
export function PostRow({ post, detail = post.idea === null ? undefined : visibleText(post.idea) }: { post: Row; detail?: string }) {
  return (
    <li data-testid="post-row">
      <Link
        href={postPath(post.id)}
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5"
      >
        <span className="min-w-0">
          <span className="block break-words font-medium text-white">{visibleText(post.title)}</span>
          <span className="mt-1 block break-words text-xs text-slate-400">
            {plannedText(post.planned_at)} · {postPlace(post)}
          </span>
          {detail === undefined ? null : <span className="mt-1 block break-words text-xs text-slate-300">{detail}</span>}
        </span>
        <PostChips post={post} />
      </Link>
    </li>
  );
}
