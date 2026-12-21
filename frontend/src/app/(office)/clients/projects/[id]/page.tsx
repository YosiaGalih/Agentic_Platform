import type { Metadata } from 'next';
import { Suspense } from 'react';

import { ProjectDetail } from '@/components/clients/ProjectDetail';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Proyek klien — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense fallback={<LoadingState />}>
      <ProjectDetail projectId={id} />
    </Suspense>
  );
}
