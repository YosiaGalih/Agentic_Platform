import type { Metadata } from 'next';

import { KopiReports } from '@/components/kopi/KopiReports';

export const metadata: Metadata = { title: 'Laporan harian Kopi — KOPI BUKA TUTUP' };

// Where the notice of a closed day leads. The date is validated by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ date: string }> }) {
  const { date } = await params;
  return <KopiReports initialDay={date} />;
}
