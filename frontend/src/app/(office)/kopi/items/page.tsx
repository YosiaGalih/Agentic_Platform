import type { Metadata } from 'next';

import { ItemList } from '@/components/kopi/ItemList';

export const metadata: Metadata = { title: 'Bahan & Stok — KOPI BUKA TUTUP' };

export default function Page() {
  return <ItemList />;
}
