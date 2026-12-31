import type { Metadata } from 'next';

import { NewPost } from '@/components/marketing/NewPost';

export const metadata: Metadata = { title: 'Kiriman baru — KOPI BUKA TUTUP' };

const one = (value: string | string[] | undefined) => (typeof value === 'string' ? value : undefined);

// All are only a start: the unit must be one the user may write in, the day a day of the calendar, the campaign an id.
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { unit, day, campaign } = await searchParams;
  return <NewPost unitId={one(unit)} day={one(day)} campaign={one(campaign)} />;
}
