import type { Metadata } from 'next';

import { Receivables } from '@/components/finance/Receivables';

export const metadata: Metadata = { title: 'Piutang — KOPI BUKA TUTUP' };

export default function Page() {
  return <Receivables />;
}
