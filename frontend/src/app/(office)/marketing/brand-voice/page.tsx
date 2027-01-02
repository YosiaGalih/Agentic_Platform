import type { Metadata } from 'next';

import { BrandVoice } from '@/components/marketing/BrandVoice';

export const metadata: Metadata = { title: 'Gaya bahasa — KOPI BUKA TUTUP' };

export default function Page() {
  return <BrandVoice />;
}
