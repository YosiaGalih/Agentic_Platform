import type { Metadata } from 'next';
import { Suspense } from 'react';

import { CashFlow } from '@/components/finance/CashFlow';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Arus kas — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <CashFlow />
    </Suspense>
  );
}
