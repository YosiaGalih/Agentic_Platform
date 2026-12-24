import type { Metadata } from 'next';

import { ProjectView } from '@/components/studio/ProjectView';

export const metadata: Metadata = { title: 'Proyek kreatif — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ProjectView projectId={id} />;
}
