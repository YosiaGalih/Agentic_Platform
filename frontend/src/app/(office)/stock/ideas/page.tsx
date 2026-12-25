import type { Metadata } from 'next';

import { IdeaBoard } from '@/components/stock/IdeaBoard';

export const metadata: Metadata = { title: 'Ide stock — KOPI BUKA TUTUP' };

export default function StockIdeasPage() {
  return <IdeaBoard />;
}
