import Link from 'next/link';

import { isUuid } from '@/lib/safeText';

/** Where the drafts of the content calendar are: the one post, or the list of ideas. */
export function DraftedPosts({ postIds }: { postIds: readonly unknown[] }) {
  const ids = postIds.filter((id): id is string => typeof id === 'string' && isUuid(id));
  const [first] = ids;
  if (first === undefined) {
    return null;
  }
  return (
    <Link href={ids.length === 1 ? `/marketing/posts/${first}` : '/marketing?view=IDEAS'} className="inline-block text-sm text-violet-300 hover:underline">
      {ids.length === 1 ? 'Buka drafnya di kalender' : `Lihat ${ids.length} idenya di kalender`}
    </Link>
  );
}
