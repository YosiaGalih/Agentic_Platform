'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatQuantity, formatUnitCost, formatValue, movementLabel } from '@/lib/kopiFormat';
import type { KopiItem, KopiMovement, KopiStockCard } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, inputClass, labelClass, LoadingState } from '../ui';

const PAGE = 200;

/** `date` (YYYY-MM-DD) minus `days` calendar days. Dates only, no money. */
export function daysBefore(date: string, days: number): string {
  const [year, month, day] = date.split('-').map((part) => Number(part));
  const value = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1));
  value.setUTCDate(value.getUTCDate() - days);
  return value.toISOString().slice(0, 10);
}

function signed(quantity: string, unit: string): string {
  const text = formatQuantity(quantity, unit);
  return quantity.trim().startsWith('-') || /^0(\.0+)?$/.test(quantity.trim()) ? text : `+${text}`;
}

/**
 * The stock card of one item: every movement of a period of business days, oldest first, with the balance after
 * each (all from the API). Cost and value columns exist only for kopi.costs.read.
 */
export function StockCard({ item, showCosts }: { item: KopiItem; showCosts: boolean }) {
  const today = jakartaToday();
  const [from, setFrom] = useState(daysBefore(today, 30));
  const [to, setTo] = useState(today);
  // Later pages belong to the first page they extend: a new period (or a reload) drops them without an effect.
  const [more, setMore] = useState<{ base: KopiStockCard; movements: KopiMovement[]; next: number | null; error?: unknown } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const fromId = useId();
  const toId = useId();
  const card = useApiResource<KopiStockCard>(`/api/v1/kopi/stock/${item.id}/card`, { from, to, limit: PAGE });
  const extra = more && card.data && more.base === card.data ? more : null;

  const movements = [...(card.data?.movements ?? []), ...(extra?.movements ?? [])];
  const next = extra ? extra.next : (card.data?.next_after_seq ?? null);

  async function loadMore() {
    const base = card.data;
    if (next === null || !base) return;
    setLoadingMore(true);
    try {
      const page = await api.get<KopiStockCard>(`/api/v1/kopi/stock/${item.id}/card`, { from, to, limit: PAGE, after_seq: next });
      setMore({ base, movements: [...(extra?.movements ?? []), ...page.movements], next: page.next_after_seq });
    } catch (caught) {
      setMore({ base, movements: extra?.movements ?? [], next, error: caught });
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <div className="space-y-3" data-testid="kopi-stock-card">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor={fromId} className={labelClass}>
            Dari tanggal
          </label>
          <input id={fromId} type="date" className={inputClass} value={from} onChange={(event) => setFrom(event.target.value)} />
        </div>
        <div>
          <label htmlFor={toId} className={labelClass}>
            Sampai tanggal
          </label>
          <input id={toId} type="date" className={inputClass} value={to} onChange={(event) => setTo(event.target.value)} />
        </div>
      </div>
      {card.error ? <ErrorBanner message={describeKopiError(card.error)} /> : null}
      {!card.data && !card.error ? <LoadingState /> : null}
      {card.data && movements.length === 0 ? <EmptyState>Tidak ada pergerakan stok pada periode ini.</EmptyState> : null}
      {movements.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-400">
              <tr>
                <th scope="col" className="py-2 pr-3">Tanggal usaha</th>
                <th scope="col" className="py-2 pr-3">Jenis</th>
                <th scope="col" className="py-2 pr-3 text-right">Jumlah</th>
                <th scope="col" className="py-2 pr-3 text-right">Saldo</th>
                {showCosts ? (
                  <>
                    <th scope="col" className="py-2 pr-3 text-right">Biaya per satuan</th>
                    <th scope="col" className="py-2 text-right">Nilai</th>
                  </>
                ) : null}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/5">
              {movements.map((movement) => (
                <tr key={movement.seq} data-testid="kopi-movement" data-kind={movement.kind}>
                  <td className="py-2 pr-3 tabular-nums text-slate-300">{movement.business_date}</td>
                  <td className="py-2 pr-3 text-slate-100">{movementLabel(movement.kind)}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">{signed(movement.quantity, item.base_unit)}</td>
                  <td className="py-2 pr-3 text-right tabular-nums text-slate-100">{formatQuantity(movement.on_hand_after, item.base_unit)}</td>
                  {showCosts ? (
                    <>
                      <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{formatUnitCost(movement.unit_cost)}</td>
                      <td className="py-2 text-right tabular-nums text-slate-300">{formatValue(movement.value)}</td>
                    </>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {extra?.error ? <ErrorBanner message={describeKopiError(extra.error)} /> : null}
      {next !== null ? (
        <button type="button" className={buttonClass.secondary} disabled={loadingMore} onClick={() => void loadMore()}>
          {loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
        </button>
      ) : null}
    </div>
  );
}
