import type { Metadata } from 'next';
import { Suspense } from 'react';

import { ProjectBoard } from '@/components/clients/ProjectBoard';
import { LoadingState } from '@/components/ui';

export const metadata: Metadata = { title: 'Proyek klien — KOPI BUKA TUTUP' };

export default function ClientProjectsPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <ProjectBoard />
    </Suspense>
  );
}
