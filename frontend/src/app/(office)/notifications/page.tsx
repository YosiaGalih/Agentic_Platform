import type { Metadata } from 'next';

import { NotificationsView } from '@/components/notifications/NotificationsView';

export const metadata: Metadata = { title: 'Notifikasi — KOPI BUKA TUTUP' };

export default function Page() {
  return <NotificationsView />;
}
