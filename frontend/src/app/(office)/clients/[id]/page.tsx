import type { Metadata } from 'next';

import { ClientDetail } from '@/components/clients/ClientDetail';

export const metadata: Metadata = { title: 'Klien — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ClientDetail clientId={id} />;
}
