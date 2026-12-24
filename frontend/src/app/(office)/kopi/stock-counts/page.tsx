import type { Metadata } from 'next';

import { StockCountPage } from '@/components/kopi/InventoryPages';

export const metadata: Metadata = { title: 'Stock Opname — KOPI BUKA TUTUP' };

export default function Page() {
  return <StockCountPage />;
}
