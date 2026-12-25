'use client';

import Link from 'next/link';

import { formatMoney } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import type { StockItemRoyalty } from '@/lib/types';

import { EmptyState } from '../ui';

const CELL = 'px-3 py-2 text-right tabular-nums';

/**
 * What the item earned, per currency and never converted: the OK lines of posted imports matched to its
 * submissions (DESIGN section 5.9). The sums come from the API as decimal strings and are shown as they are.
 */
export function ItemRoyalties({ royalties }: { royalties: StockItemRoyalty[] }) {
  return (
    <div className="space-y-3">
      {royalties.length === 0 ? (
        <EmptyState>Belum ada royalti terposting.</EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm text-slate-200">
            <thead className="text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th scope="col" className="px-3 py-2 text-left">
                  Mata uang
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  Bruto
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  Potongan
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  Neto
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  Unit
                </th>
                <th scope="col" className="px-3 py-2 text-right">
                  Baris
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/10">
              {royalties.map((entry) => (
                <tr key={entry.currency} data-testid="item-royalty-row">
                  <td className="px-3 py-2">{visibleText(entry.currency)}</td>
                  <td className={CELL} data-testid="item-royalty-gross">
                    {formatMoney(entry.gross, entry.currency)}
                  </td>
                  <td className={CELL} data-testid="item-royalty-withholding">
                    {formatMoney(entry.withholding, entry.currency)}
                  </td>
                  <td className={CELL} data-testid="item-royalty-net">
                    {formatMoney(entry.net, entry.currency)}
                  </td>
                  <td className={CELL} data-testid="item-royalty-units">
                    {entry.units}
                  </td>
                  <td className={CELL}>{entry.lines}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-slate-400">
        Dijumlahkan per mata uang dan tidak dikonversi. Per bulan dan per marketplace:{' '}
        <Link href="/stock/reports" className="text-violet-200 hover:underline">
          Laporan performa
        </Link>
        .
      </p>
    </div>
  );
}
