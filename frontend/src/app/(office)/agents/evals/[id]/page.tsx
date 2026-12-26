import type { Metadata } from 'next';

import { EvalDetail } from '@/components/agents/evals/EvalDetail';

export const metadata: Metadata = { title: 'Hasil evaluasi — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <EvalDetail evalId={id} />;
}
