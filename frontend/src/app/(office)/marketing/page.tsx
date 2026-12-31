import type { Metadata } from 'next';

import { MarketingCalendar } from '@/components/marketing/MarketingCalendar';

export const metadata: Metadata = { title: 'Kalender konten — KOPI BUKA TUTUP' };

export default function MarketingPage() {
  return <MarketingCalendar />;
}
