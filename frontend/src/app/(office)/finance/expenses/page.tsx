import type { Metadata } from 'next';
import { Suspense } from 'react';

import { ExpenseList } from '@/components/finance/ExpenseList';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Biaya & tagihan — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <ExpenseList />
    </Suspense>
  );
}
