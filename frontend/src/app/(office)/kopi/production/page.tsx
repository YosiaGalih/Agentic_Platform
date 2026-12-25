import type { Metadata } from 'next';

import { ProductionPage } from '@/components/kopi/InventoryPages';

export const metadata: Metadata = { title: 'Produksi — KOPI BUKA TUTUP' };

export default function Page() {
  return <ProductionPage />;
}
