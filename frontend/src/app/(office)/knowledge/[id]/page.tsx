import type { Metadata } from 'next';
import { Suspense } from 'react';

import { DocumentView } from '@/components/knowledge/DocumentView';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Dokumen — KOPI BUKA TUTUP' };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense fallback={<LoadingState label="Memuat dokumen…" />}>
      <DocumentView key={id} id={id} />
    </Suspense>
  );
}
