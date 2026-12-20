import type { Metadata } from 'next';

import { ItemList } from '@/components/stock/ItemList';

export const metadata: Metadata = { title: 'Katalog item stock — KOPI BUKA TUTUP' };

// `idea` narrows the list to one idea's items; the view validates it (UUID) before it reaches the API.
export default async function StockItemsPage({ searchParams }: { searchParams: Promise<{ idea?: string | string[] }> }) {
  const { idea } = await searchParams;
  return <ItemList ideaId={typeof idea === 'string' ? idea : undefined} />;
}
