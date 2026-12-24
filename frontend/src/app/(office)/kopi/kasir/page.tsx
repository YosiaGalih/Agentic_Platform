import type { Metadata } from 'next';
import { Suspense } from 'react';

import { Kasir } from '@/components/kopi/Kasir';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Kasir — KOPI BUKA TUTUP' };

// The screen reads `?order=` (a draft to carry on with), so it renders inside Suspense.
export default function Page() {
  return (
    <Suspense fallback={<LoadingState />}>
      <Kasir />
    </Suspense>
  );
}
