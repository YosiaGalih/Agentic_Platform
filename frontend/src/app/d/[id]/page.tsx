import type { Metadata } from 'next';

import { RedeemPage } from '@/components/delivery/RedeemPage';

export const metadata: Metadata = {
  title: 'Unduh video — KOPI BUKA TUTUP',
  robots: { index: false, follow: false },
  // Every page is sent with Referrer-Policy: no-referrer (next.config.ts); this keeps the policy for this page
  // should it ever be served without that header.
  referrer: 'no-referrer',
};

// Public: no session. The id is validated (UUID) by the view before it becomes part of an API path, and the
// link's secret stays in the URL fragment, which never reaches this server.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <RedeemPage linkId={id} />;
}
