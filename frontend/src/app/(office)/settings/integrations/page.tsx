import type { Metadata } from 'next';

import { IntegrationsView } from '@/components/settings/IntegrationsView';

export const metadata: Metadata = { title: 'Integrasi — KOPI BUKA TUTUP' };

export default function Page() {
  return <IntegrationsView />;
}
