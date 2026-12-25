import type { Metadata } from 'next';

import { WastePage } from '@/components/kopi/InventoryPages';

export const metadata: Metadata = { title: 'Waste — KOPI BUKA TUTUP' };

export default function Page() {
  return <WastePage />;
}
