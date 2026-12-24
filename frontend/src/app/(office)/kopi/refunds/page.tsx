import type { Metadata } from 'next';

import { RefundList } from '@/components/kopi/RefundList';

export const metadata: Metadata = { title: 'Refund Kopi — KOPI BUKA TUTUP' };

export default function Page() {
  return <RefundList />;
}
