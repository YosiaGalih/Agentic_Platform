import type { Metadata } from 'next';

import { UsersView } from '@/components/settings/UsersView';

export const metadata: Metadata = { title: 'Pengguna & Role — KOPI BUKA TUTUP' };

export default function UsersPage() {
  return <UsersView />;
}
