import type { Metadata } from 'next';

import { ClientSettings } from '@/components/clients/ClientSettings';

export const metadata: Metadata = { title: 'Rate card & profil klien — KOPI BUKA TUTUP' };

export default function ClientSettingsPage() {
  return <ClientSettings />;
}
