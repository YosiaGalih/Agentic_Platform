import type { Metadata } from 'next';
import { Suspense } from 'react';

import { InvoiceList } from '@/components/clients/InvoiceList';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Invoice — KOPI BUKA TUTUP' };

export default function InvoicesPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <InvoiceList />
    </Suspense>
  );
}
