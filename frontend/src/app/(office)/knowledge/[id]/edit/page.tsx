import type { Metadata } from 'next';

import { EditDocument } from '@/components/knowledge/EditDocument';

export const metadata: Metadata = { title: 'Ubah dokumen — KOPI BUKA TUTUP' };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <EditDocument key={id} id={id} />;
}
