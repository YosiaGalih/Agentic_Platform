import type { ReactNode } from 'react';

import { formatDateTime } from '@/lib/format';
import { differenceText, formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiPayout } from '@/lib/types';

import { EmptyState } from '../ui';

const HEAD = ['Kanal', 'Periode', 'Masuk rekening', 'Harapan', 'Selisih', 'Referensi', 'Dicatat'];

function Table({ children }: { children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
          <tr>
            {HEAD.map((label) => (
              <th key={label} className="py-1 pr-3">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

/** The payouts, latest period first; the expected amount is computed now from the orders the period covers. */
export function PayoutList({ payouts }: { payouts: KopiPayout[] }) {
  if (payouts.length === 0) {
    return <EmptyState>Belum ada pencairan yang dicatat.</EmptyState>;
  }
  return (
    <Table>
      {payouts.map((payout) => (
        <tr key={payout.id} className="border-t border-white/5" data-testid="kopi-payout-row">
          <td className="py-2 pr-3 text-white">{visibleText(payout.channel_name)}</td>
          <td className="py-2 pr-3">{`${payout.period_start} – ${payout.period_end}`}</td>
          <td className="py-2 pr-3">{formatValue(payout.amount)}</td>
          <td className="py-2 pr-3">{formatValue(payout.expected)}</td>
          <td className="py-2 pr-3">{differenceText(payout.difference)}</td>
          <td className="py-2 pr-3">
            {visibleText(payout.bank_reference)}
            {payout.note ? <span className="block text-xs text-slate-400">{visibleText(payout.note)}</span> : null}
          </td>
          <td className="py-2 pr-3 text-xs text-slate-400">{formatDateTime(payout.recorded_at)}</td>
        </tr>
      ))}
    </Table>
  );
}
