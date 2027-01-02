import type { Metadata } from 'next';

import { VideoDesk } from '@/components/stock/video/VideoDesk';

export const metadata: Metadata = { title: 'Video Otomatis — KOPI BUKA TUTUP' };

export default function Page() {
  return <VideoDesk />;
}
