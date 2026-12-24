import type { Metadata } from 'next';

import { KopiSettings } from '@/components/kopi/KopiSettings';

export const metadata: Metadata = { title: 'Pengaturan Kopi — KOPI BUKA TUTUP' };

export default function Page() {
  return <KopiSettings />;
}
