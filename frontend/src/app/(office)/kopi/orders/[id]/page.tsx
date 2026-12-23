import type { Metadata } from 'next';

import { OrderDetail } from '@/components/kopi/OrderDetail';

export const metadata: Metadata = { title: 'Pesanan — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <OrderDetail orderId={id} />;
}
