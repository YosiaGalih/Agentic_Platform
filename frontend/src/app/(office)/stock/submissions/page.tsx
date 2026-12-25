import type { Metadata } from 'next';
import { Suspense } from 'react';

import { SubmissionQueue } from '@/components/stock/SubmissionQueue';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Pengajuan marketplace — KOPI BUKA TUTUP' };

// `id` (validated as a UUID by the view) opens one submission; `approve=1` reopens its approval dialog after
// an MFA step-up. The API decides every action again.
export default function StockSubmissionsPage() {
  return (
    <Suspense fallback={<LoadingState label="Memuat pengajuan…" />}>
      <SubmissionQueue />
    </Suspense>
  );
}
