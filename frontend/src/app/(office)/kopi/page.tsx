import type { Metadata } from 'next';

import { KopiHome } from '@/components/kopi/KopiHome';

export const metadata: Metadata = { title: 'Kopi — KOPI BUKA TUTUP' };

export default function Page() {
  return <KopiHome />;
}
