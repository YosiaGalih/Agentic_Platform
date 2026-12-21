import type { Metadata } from 'next';
import { Suspense } from 'react';

import { RefundsPage } from '@/components/clients/RefundsPage';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Refund — KOPI BUKA TUTUP' };

export default function ClientRefundsPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <RefundsPage />
    </Suspense>
  );
}
