import type { Metadata } from 'next';

import { KopiReports } from '@/components/kopi/KopiReports';

export const metadata: Metadata = { title: 'Laporan Kopi — KOPI BUKA TUTUP' };

export default function Page() {
  return <KopiReports />;
}
