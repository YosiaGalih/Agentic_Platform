import type { Metadata } from 'next';

import { KopiPayouts } from '@/components/kopi/KopiPayouts';

export const metadata: Metadata = { title: 'Pencairan marketplace — KOPI BUKA TUTUP' };

export default function Page() {
  return <KopiPayouts />;
}
