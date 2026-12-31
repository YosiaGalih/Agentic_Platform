import type { Metadata } from 'next';

import { CampaignView } from '@/components/marketing/CampaignView';

export const metadata: Metadata = { title: 'Kampanye — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CampaignView key={id} campaignId={id} />;
}
