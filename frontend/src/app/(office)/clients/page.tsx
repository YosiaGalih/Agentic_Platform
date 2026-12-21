import type { Metadata } from 'next';

import { ClientList } from '@/components/clients/ClientList';

export const metadata: Metadata = { title: 'Klien — KOPI BUKA TUTUP' };

export default function ClientsPage() {
  return <ClientList />;
}
