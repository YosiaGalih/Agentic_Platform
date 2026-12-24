import type { Metadata } from 'next';

import { AssetsView } from '@/components/assets/AssetsView';

export const metadata: Metadata = { title: 'Asset Library — KOPI BUKA TUTUP' };

export default function AssetsPage() {
  return <AssetsView />;
}
