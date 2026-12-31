import type { Metadata } from 'next';
import { Suspense } from 'react';

import { KnowledgeHome } from '@/components/knowledge/KnowledgeHome';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Knowledge Base — KOPI BUKA TUTUP' };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Memuat halaman…" />}>
      <KnowledgeHome />
    </Suspense>
  );
}
