import type { Metadata } from 'next';

import { MarketingCalendar } from '@/components/marketing/MarketingCalendar';
import { isUuid } from '@/lib/safeText';
import { POST_LISTS } from '@/lib/types';

export const metadata: Metadata = { title: 'Kalender konten — KOPI BUKA TUTUP' };

// `view` is one of the calendar's lists and `unit` whose, for links from the office and the Owner's page; anything else is
// the week of the unit in the topbar.
export default async function MarketingPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { view, unit } = await searchParams;
  return <MarketingCalendar key={`${String(view)}:${String(unit)}`} view={POST_LISTS.find((list) => list === view)} unit={typeof unit === 'string' && isUuid(unit) ? unit : undefined} />;
}
