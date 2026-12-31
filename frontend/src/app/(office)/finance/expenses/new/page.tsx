import type { Metadata } from 'next';
import { Suspense } from 'react';

import { NewExpense } from '@/components/finance/NewExpense';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Catat biaya — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <NewExpense />
    </Suspense>
  );
}
