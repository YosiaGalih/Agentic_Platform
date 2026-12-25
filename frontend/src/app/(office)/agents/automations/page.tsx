import type { Metadata } from 'next';
import { Suspense } from 'react';

import { AutomationsView } from '@/components/agents/automations/AutomationsView';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Otomatisasi — KOPI BUKA TUTUP' };

// `do` and `key` reopen the dialog after an MFA step-up; the API decides whether it may happen.
export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat otomatisasi…" />}>
      <AutomationsView />
    </Suspense>
  );
}
