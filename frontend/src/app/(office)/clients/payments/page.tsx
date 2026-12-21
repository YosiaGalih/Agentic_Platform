import type { Metadata } from 'next';
import { Suspense } from 'react';

import { PaymentsPage } from '@/components/clients/PaymentsPage';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Pembayaran — KOPI BUKA TUTUP' };

export default function ClientPaymentsPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <PaymentsPage />
    </Suspense>
  );
}
