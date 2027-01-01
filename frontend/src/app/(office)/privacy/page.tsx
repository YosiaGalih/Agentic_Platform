import type { Metadata } from 'next';
import { Suspense } from 'react';

import { PrivacyHome } from '@/components/privacy/PrivacyHome';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Data Pribadi — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <PrivacyHome />
    </Suspense>
  );
}
