import type { Metadata } from 'next';

import { PostView } from '@/components/marketing/PostView';

export const metadata: Metadata = { title: 'Kiriman — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PostView key={id} postId={id} />;
}
