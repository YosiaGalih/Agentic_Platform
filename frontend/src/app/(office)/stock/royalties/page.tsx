import type { Metadata } from 'next';

import { RoyaltyImports } from '@/components/stock/RoyaltyImports';

export const metadata: Metadata = { title: 'Royalti — KOPI BUKA TUTUP' };

// Imports of the reader's STOCK_VIDEO units; upload and manual entry only for stock.royalties.import. The API
// authorizes every request again.
export default function StockRoyaltiesPage() {
  return <RoyaltyImports />;
}
