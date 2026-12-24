import type { Metadata } from 'next';

import { CashDrawer } from '@/components/kopi/CashDrawer';

export const metadata: Metadata = { title: 'Kas laci — KOPI BUKA TUTUP' };

export default function Page() {
  return <CashDrawer />;
}
