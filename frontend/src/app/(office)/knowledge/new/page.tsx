import type { Metadata } from 'next';
import { Suspense } from 'react';

import { NewDocument } from '@/components/knowledge/NewDocument';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Tulis dokumen — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <NewDocument />
    </Suspense>
  );
}
