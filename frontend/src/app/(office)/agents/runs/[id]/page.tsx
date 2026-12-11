import type { Metadata } from 'next';

import { RunDetailView } from '@/components/agents/RunDetailView';

export const metadata: Metadata = { title: 'Detail run — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <RunDetailView runId={id} />;
}
