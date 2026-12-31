import type { Metadata } from 'next';

import { PublicationQueue } from '@/components/publications/PublicationQueue';

export const metadata: Metadata = { title: 'Publikasi — KOPI BUKA TUTUP' };

export default function PublicationsPage() {
  return <PublicationQueue />;
}
