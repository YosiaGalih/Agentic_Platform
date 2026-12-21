import type { Metadata } from 'next';
import { Suspense } from 'react';

import { ReportsPage } from '@/components/clients/ReportsPage';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Laporan klien — KOPI BUKA TUTUP' };

export default function ClientReportsPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <ReportsPage />
    </Suspense>
  );
}
