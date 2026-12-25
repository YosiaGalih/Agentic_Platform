import type { Metadata } from 'next';

import { ReceiptPage } from '@/components/kopi/InventoryPages';

export const metadata: Metadata = { title: 'Pembelian — KOPI BUKA TUTUP' };

export default function Page() {
  return <ReceiptPage />;
}
