import type { Metadata } from 'next';

import { SystemHealthView } from '@/components/system/SystemHealthView';

export const metadata: Metadata = { title: 'Kesehatan Sistem — KOPI BUKA TUTUP' };

export default function Page() {
  return <SystemHealthView />;
}
