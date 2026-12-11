import type { Metadata } from 'next';

import { ApprovalsView } from '@/components/approvals/ApprovalsView';

export const metadata: Metadata = { title: 'Approvals — KOPI BUKA TUTUP' };

export default function Page() {
  return <ApprovalsView />;
}
