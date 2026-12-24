'use client';

import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatQuantity, formatUnitCost, formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiItem, KopiRecipeCost } from '@/lib/types';

import { ErrorBanner, LoadingState } from '../ui';

/** "+Rp 300", "−Rp 200" or "Rp 0" for an option's HPP change. */
function deltaText(value: string): string {
  const text = formatValue(value);
  if (text === 'Rp 0' || value.trim().startsWith('-')) {
    return text;
  }
  return `+${text}`;
}

/**
 * HPP per unit of a recipe at today's moving averages (DESIGN section 7), computed by the API; only for
 * kopi.costs.read. The caller renders this component only for such a user, so nobody else asks for the figure.
 */
export function RecipeCost({ recipeId, items }: { recipeId: string; items: readonly KopiItem[] }) {
  const cost = useApiResource<KopiRecipeCost>(`/api/v1/kopi/recipes/${recipeId}/cost`);
  if (cost.error) {
    return <ErrorBanner message={describeKopiError(cost.error)} />;
  }
  if (!cost.data) {
    return <LoadingState label="Menghitung HPP…" />;
  }
  const data = cost.data;
  const unitOf = (itemId: string) => items.find((item) => item.id === itemId)?.base_unit ?? '';
  return (
    <div className="space-y-3 text-sm" data-testid="kopi-recipe-cost">
      <div className="flex flex-wrap items-baseline gap-3">
        <span className="text-slate-400">HPP per unit</span>
        <span className="text-xl font-semibold tabular-nums text-white">{formatValue(data.base_hpp)}</span>
        {data.standard_unit_cost ? <span className="text-slate-300">{`· biaya per satuan hasil ${formatUnitCost(data.standard_unit_cost)}`}</span> : null}
      </div>
      <table className="w-full text-left">
        <thead className="text-xs uppercase text-slate-400">
          <tr>
            <th scope="col" className="py-1 pr-3">Bahan</th>
            <th scope="col" className="py-1 pr-3 text-right">Jumlah</th>
            <th scope="col" className="py-1 pr-3 text-right">Biaya rata-rata</th>
            <th scope="col" className="py-1 text-right">Nilai</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/5">
          {data.lines.map((line) => (
            <tr key={line.item_id}>
              <td className="py-1 pr-3 text-slate-200">{visibleText(line.item_code)}</td>
              <td className="py-1 pr-3 text-right tabular-nums">{formatQuantity(line.quantity, unitOf(line.item_id))}</td>
              <td className="py-1 pr-3 text-right tabular-nums">{formatUnitCost(line.avg_cost)}</td>
              <td className="py-1 text-right tabular-nums">{formatValue(line.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.options.length > 0 ? (
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-300">
          {data.options.map((option) => (
            <li key={option.code}>{`${visibleText(option.code)} ${deltaText(option.hpp_delta)}`}</li>
          ))}
        </ul>
      ) : null}
      <p className="text-xs text-slate-500">Dihitung dari biaya rata-rata saat ini; HPP pesanan dicatat saat pesanan dibuat.</p>
    </div>
  );
}
