'use client';

import { formatPercent, formatValue } from '@/lib/kopiFormat';
import type { KopiOrderTotals } from '@/lib/types';

const MINUS = '\u2212';

function isZero(value: string): boolean {
  return /^0+(\.0+)?$/.test(value);
}

/**
 * An order's totals exactly as the API computed them (costing.py): this component adds nothing up. The platform
 * fee and the HPP appear only when the API sends them (HPP needs kopi.costs.read).
 */
export function OrderTotals({ totals }: { totals: KopiOrderTotals }) {
  const rows: [string, string][] = [['Subtotal', formatValue(totals.subtotal)]];
  if (!isZero(totals.promo)) {
    rows.push([totals.promo_percent !== null ? `Promo kanal ${totals.promo_percent}%` : 'Promo kanal', `${MINUS}${formatValue(totals.promo)}`]);
  }
  if (!isZero(totals.discount)) {
    rows.push(['Diskon', `${MINUS}${formatValue(totals.discount)}`]);
  }
  return (
    <dl className="space-y-1 text-sm" data-testid="kopi-order-totals">
      {rows.map(([label, value]) => (
        <div key={label} className="flex justify-between text-slate-300">
          <dt>{label}</dt>
          <dd className="tabular-nums">{value}</dd>
        </div>
      ))}
      <div className="flex justify-between border-t border-white/10 pt-1 text-base font-semibold text-white">
        <dt>Total</dt>
        <dd className="tabular-nums" data-testid="kopi-order-total">
          {formatValue(totals.total)}
        </dd>
      </div>
      {!isZero(totals.platform_fee) ? (
        <div className="flex justify-between text-xs text-slate-400">
          <dt>{`Potongan platform ${formatPercent(totals.fee_percent)}`}</dt>
          <dd className="tabular-nums">{`${MINUS}${formatValue(totals.platform_fee)}`}</dd>
        </div>
      ) : null}
      {totals.hpp_total !== null ? (
        <div className="flex justify-between text-xs text-slate-400">
          <dt>HPP pesanan</dt>
          <dd className="tabular-nums" data-testid="kopi-order-hpp">
            {formatValue(totals.hpp_total)}
          </dd>
        </div>
      ) : null}
    </dl>
  );
}
