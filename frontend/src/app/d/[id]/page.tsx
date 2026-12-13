import type { Metadata } from 'next';

import { RedeemPage } from '@/components/delivery/RedeemPage';

export const metadata: Metadata = {
  title: 'Unduh video — KOPI BUKA TUTUP',
  robots: { index: false, follow: false },
  // The edge sends Referrer-Policy: no-referrer as well; this keeps it when the page is served without it.
  referrer: 'no-referrer',
};

// Public: no session. The id is validated (UUID) by the view before it becomes part of an API path, and the
// link's secret stays in the URL fragment, which never reaches this server.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <RedeemPage linkId={id} />;
}
