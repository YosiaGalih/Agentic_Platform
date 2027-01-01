import Link from 'next/link';

import { formatValue, GROSS_PROFIT_NOTE } from '@/lib/kopiFormat';
import type { KopiCards } from '@/lib/types';

/** `wide`: an amount needs the whole row; beside another card it would run over the edge. */
type Card = { key: keyof KopiCards; label: string; href: string; wide?: true; value: (cards: KopiCards) => string };

const count = (key: keyof KopiCards) => (cards: KopiCards) => String(cards[key]);

// A card is null when the reader may not see or act on it (the API decides); a null card is not shown.
const CARDS: readonly Card[] = [
  { key: 'net_sales_today', label: 'Penjualan bersih hari ini', href: '/kopi/reports', wide: true, value: (cards) => formatValue(cards.net_sales_today) },
  { key: 'gross_profit_yesterday', label: 'Laba kotor kemarin', href: '/kopi/reports', wide: true, value: (cards) => formatValue(cards.gross_profit_yesterday) },
  { key: 'yesterday_closed', label: 'Tutup hari kemarin', href: '/kopi/day-close', value: (cards) => (cards.yesterday_closed ? 'Sudah' : 'Belum') },
  { key: 'low_stock', label: 'Stok menipis atau minus', href: '/kopi/items', value: count('low_stock') },
  { key: 'pending_discounts', label: 'Diskon menunggu persetujuan', href: '/kopi/orders', value: count('pending_discounts') },
  { key: 'pending_stock_counts', label: 'Opname menunggu persetujuan', href: '/kopi/stock-counts', value: count('pending_stock_counts') },
  { key: 'pending_refunds', label: 'Refund menunggu persetujuan', href: '/kopi/refunds', value: count('pending_refunds') },
];

/** One figure of the office view and the page where something can be done about it. */
export function CardLink({ href, testId, label, value }: { href: string; testId: string; label: string; value: string }) {
  return (
    <Link
      href={href}
      data-testid={testId}
      className="flex flex-wrap items-center justify-between gap-x-3 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-200 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
    >
      {/* A word such as "Belum" goes below the label when the card is too narrow for both. */}
      <span className="min-w-0 flex-1 basis-16">{label}</span>
      <span className="text-lg font-semibold text-white">{value}</span>
    </Link>
  );
}

/**
 * The KOPI BUKA TUTUP cards of the office view (DESIGN section 5.9): today's net sales, yesterday's gross profit
 * once the day is closed, low stock and what waits for approval. Every number is the API's; gross profit carries
 * its note, since it is not net profit.
 */
export function KopiCardList({ name, cards }: { name: string; cards: KopiCards | null | undefined }) {
  if (!cards) return null;
  const shown = CARDS.filter((card) => cards[card.key] !== null && cards[card.key] !== undefined);
  if (shown.length === 0) return null;
  return (
    <div className="mt-4">
      <ul className="grid gap-2 sm:grid-cols-2" aria-label={`Ringkasan ${name}`}>
        {shown.map((card) => (
          <li key={card.key} className={card.wide ? 'sm:col-span-2' : undefined}>
            <CardLink href={card.href} testId="kopi-card" label={card.label} value={card.value(cards)} />
          </li>
        ))}
      </ul>
      {cards.gross_profit_yesterday !== null && cards.gross_profit_yesterday !== undefined ? (
        <p className="mt-2 text-xs text-slate-400">{GROSS_PROFIT_NOTE}</p>
      ) : null}
    </div>
  );
}
