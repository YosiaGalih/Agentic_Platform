import type { Metadata } from 'next';

import { OrderList } from '@/components/kopi/OrderList';

export const metadata: Metadata = { title: 'Pesanan — KOPI BUKA TUTUP' };

export default function Page() {
  return <OrderList />;
}
