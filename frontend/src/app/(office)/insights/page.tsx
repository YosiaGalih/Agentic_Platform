import type { Metadata } from 'next';

import { InsightsView } from '@/components/insights/InsightsView';

export const metadata: Metadata = { title: 'Ringkasan & Rekomendasi — KOPI BUKA TUTUP' };

export default function Page() {
  return <InsightsView />;
}
