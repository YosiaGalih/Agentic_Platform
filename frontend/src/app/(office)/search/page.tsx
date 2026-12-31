import type { Metadata } from 'next';
import { Suspense } from 'react';

import { SearchPage } from '@/components/search/SearchPage';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Cari — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <SearchPage />
    </Suspense>
  );
}
