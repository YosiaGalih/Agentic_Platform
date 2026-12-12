import type { Metadata } from 'next';

import { ApprovalDetailView } from '@/components/approvals/ApprovalDetailView';

export const metadata: Metadata = { title: 'Detail approval — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ApprovalDetailView approvalId={id} />;
}
