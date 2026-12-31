import type { Metadata } from 'next';

import { CampaignList } from '@/components/marketing/CampaignList';

export const metadata: Metadata = { title: 'Kampanye — KOPI BUKA TUTUP' };

export default function Page() {
  return <CampaignList />;
}
