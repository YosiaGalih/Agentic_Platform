import type { Metadata } from 'next';
import { Suspense } from 'react';

import { FinanceHome } from '@/components/finance/FinanceHome';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Keuangan — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <FinanceHome />
    </Suspense>
  );
}
