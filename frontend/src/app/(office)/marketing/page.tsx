import type { Metadata } from 'next';

import { MarketingCalendar } from '@/components/marketing/MarketingCalendar';
import { POST_LISTS } from '@/lib/types';

export const metadata: Metadata = { title: 'Kalender konten — KOPI BUKA TUTUP' };

// `view` is one of the calendar's lists, for links from the office and the Owner's page; anything else is the week.
export default async function MarketingPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { view } = await searchParams;
  return <MarketingCalendar key={String(view)} view={POST_LISTS.find((list) => list === view)} />;
}
