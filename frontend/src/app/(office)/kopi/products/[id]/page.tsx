import type { Metadata } from 'next';

import { ProductDetail } from '@/components/kopi/ProductDetail';

export const metadata: Metadata = { title: 'Produk — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ProductDetail productId={id} />;
}
