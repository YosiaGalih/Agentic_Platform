import type { Metadata } from 'next';
import { Suspense } from 'react';

import { ImportDetail } from '@/components/stock/ImportDetail';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Impor royalti — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path; `approve=1` or `void=1`
// reopens a dialog after an MFA step-up. The API decides every action again.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense fallback={<LoadingState label="Memuat impor…" />}>
      <ImportDetail importId={id} />
    </Suspense>
  );
}
