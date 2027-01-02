import type { Metadata } from 'next';
import { Suspense } from 'react';

import { ExpenseView } from '@/components/finance/ExpenseView';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Biaya — KOPI BUKA TUTUP' };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense fallback={<LoadingState label="Memuat biaya…" />}>
      <ExpenseView key={id} id={id} />
    </Suspense>
  );
}
