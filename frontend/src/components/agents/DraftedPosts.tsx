import Link from 'next/link';

import { kopiUnitsWith, PERMISSIONS } from '@/lib/permissions';
import { isUuid } from '@/lib/safeText';
import { useMe } from '@/lib/session';

/** Where the drafts of the content calendar are: the one post, or the list of ideas. */
export function DraftedPosts({ postIds }: { postIds: readonly unknown[] }) {
  const ids = postIds.filter((id): id is string => typeof id === 'string' && isUuid(id));
  return ids.length > 0 ? <CalendarLink ids={ids} /> : null;
}

/** Only the coffee shop has such drafts, and its calendar is closed to who does not read its marketing. */
function CalendarLink({ ids }: { ids: string[] }) {
  const shop = kopiUnitsWith(useMe(), PERMISSIONS.marketingRead)[0];
  if (shop === undefined) {
    return null;
  }
  return (
    <Link href={ids.length === 1 ? `/marketing/posts/${ids[0]}` : `/marketing?view=IDEAS&unit=${shop.id}`} className="inline-block text-sm text-violet-300 hover:underline">
      {ids.length === 1 ? 'Buka drafnya di kalender' : `Lihat ${ids.length} idenya di kalender`}
    </Link>
  );
}
