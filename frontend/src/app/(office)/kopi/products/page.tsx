import type { Metadata } from 'next';

import { ProductList } from '@/components/kopi/ProductList';

export const metadata: Metadata = { title: 'Produk & Harga — KOPI BUKA TUTUP' };

export default function Page() {
  return <ProductList />;
}
