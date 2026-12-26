import type { Metadata } from 'next';
import { Suspense } from 'react';

import { EvalsView } from '@/components/agents/evals/EvalsView';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Evaluasi AI — KOPI BUKA TUTUP' };

// `start` and `cap` reopen the dialog with its choice after an MFA step-up; the API decides whether it may start.
export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat evaluasi…" />}>
      <EvalsView />
    </Suspense>
  );
}
