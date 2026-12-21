import type { Metadata } from 'next';
import { Suspense } from 'react';

import { QuoteList } from '@/components/clients/QuoteList';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Penawaran — KOPI BUKA TUTUP' };

export default function QuotesPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <QuoteList />
    </Suspense>
  );
}
