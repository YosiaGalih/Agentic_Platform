import type { Metadata } from 'next';

import { PublicationView } from '@/components/publications/PublicationView';

export const metadata: Metadata = { title: 'Publikasi — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PublicationView key={id} publicationId={id} />;
}
