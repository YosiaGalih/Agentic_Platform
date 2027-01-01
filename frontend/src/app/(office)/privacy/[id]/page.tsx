import type { Metadata } from 'next';

import { RequestView } from '@/components/privacy/RequestView';

export const metadata: Metadata = { title: 'Permintaan data pribadi — KOPI BUKA TUTUP' };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <RequestView key={id} id={id} />;
}
