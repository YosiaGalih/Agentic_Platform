import type { Metadata } from 'next';

import { StockPlatforms } from '@/components/settings/StockPlatforms';

export const metadata: Metadata = { title: 'Marketplace Stock — KOPI BUKA TUTUP' };

export default function StockPlatformsPage() {
  return <StockPlatforms />;
}
