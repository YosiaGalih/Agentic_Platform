'use client';

import { formatRupiah } from '@/lib/clientFormat';
import type { QuoteVersion } from '@/lib/types';

function Row({ term, value, strong = false }: { term: string; value: string; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-slate-400">{term}</dt>
      <dd className={strong ? 'font-semibold tabular-nums text-white' : 'tabular-nums text-slate-100'}>{value}</dd>
    </div>
  );
}

/**
 * The totals of a quote version exactly as the API computed and stored them (DESIGN section 5.2): the browser
 * never adds, multiplies or rounds money. `stale` says the form changed since; the totals come back only from
 * the API's answer to "Simpan draf".
 */
export function QuoteTotals({ version, stale = false, testId = 'quote-totals' }: { version: QuoteVersion; stale?: boolean; testId?: string }) {
  return (
    <div data-testid={testId} className="space-y-2 rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm">
      <dl className="space-y-1">
        <Row term="Subtotal" value={formatRupiah(version.subtotal)} />
        <Row term={`Diskon ${version.discount_percent}%`} value={`− ${formatRupiah(version.discount_amount)}`} />
        <Row term="Total" value={formatRupiah(version.total)} strong />
        <Row term={`DP ${version.dp_percent}%`} value={formatRupiah(version.dp_amount)} />
        <Row term="Pelunasan" value={formatRupiah(version.final_amount)} />
        <Row term="Jumlah video" value={`${version.video_count} video`} />
      </dl>
      <p className="text-xs text-slate-500">Tanpa PPN. Total dihitung oleh sistem dari rate card yang aktif.</p>
      {stale ? (
        <p role="status" className="rounded border border-amber-400/30 bg-amber-500/10 px-2 py-1 text-xs text-amber-100">
          Total belum dihitung ulang. Simpan draf untuk mendapatkan total dari sistem.
        </p>
      ) : null}
    </div>
  );
}
