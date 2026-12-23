import type { Metadata } from 'next';

import { ItemDetail } from '@/components/kopi/ItemDetail';

export const metadata: Metadata = { title: 'Barang — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ItemDetail itemId={id} />;
}
