import type { Metadata } from 'next';

import { CustomerList } from '@/components/kopi/CustomerList';

export const metadata: Metadata = { title: 'Pelanggan — KOPI BUKA TUTUP' };

export default function Page() {
  return <CustomerList />;
}
