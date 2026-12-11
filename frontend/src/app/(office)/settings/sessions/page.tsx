import type { Metadata } from 'next';

import { SessionsView } from '@/components/settings/SessionsView';

export const metadata: Metadata = { title: 'Sesi Login — KOPI BUKA TUTUP' };

export default function SessionsPage() {
  return <SessionsView />;
}
