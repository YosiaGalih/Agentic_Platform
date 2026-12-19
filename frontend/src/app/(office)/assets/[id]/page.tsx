import type { Metadata } from 'next';

import { AssetDetailView } from '@/components/assets/AssetDetailView';

export const metadata: Metadata = { title: 'Detail aset — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AssetDetailView assetId={id} />;
}
