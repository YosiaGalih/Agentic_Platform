import type { Metadata } from 'next';
import { Suspense } from 'react';

import { DayClosePanel } from '@/components/kopi/DayClosePanel';

export const metadata: Metadata = { title: 'Tutup hari — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense>
      <DayClosePanel />
    </Suspense>
  );
}
