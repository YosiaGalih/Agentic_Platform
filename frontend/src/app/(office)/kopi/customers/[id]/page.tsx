import type { Metadata } from 'next';

import { CustomerDetail } from '@/components/kopi/CustomerDetail';

export const metadata: Metadata = { title: 'Pelanggan — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CustomerDetail customerId={id} />;
}
