import type { Metadata } from 'next';

import { VideoView } from '@/components/stock/video/VideoView';

export const metadata: Metadata = { title: 'Video — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <VideoView key={id} videoId={id} />;
}
