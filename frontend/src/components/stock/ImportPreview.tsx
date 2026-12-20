'use client';

import { useMemo, useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { usePaginatedList } from '@/lib/hooks';
import {
  describeRoyaltyError,
  formatMoney,
  lineErrorText,
  MATCH_STATUS_LABELS,
  MATCH_STATUS_TONES,
  PARSE_STATUS_LABELS,
  PARSE_STATUS_TONES,
} from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import { PARSE_STATUSES, type RoyaltyImport, type RoyaltyLine, type RoyaltyTotal } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, inputClass, LoadingState } from '../ui';

/** Per currency, gross, withholding and net in separate columns: they are never added together. */
export function TotalsTable({ totals, rowTestId, cellPrefix }: { totals: RoyaltyTotal[]; rowTestId: string; cellPrefix: string }) {
  return (
    <table className="w-full text-left text-sm">
      <thead className="text-xs uppercase tracking-wide text-slate-400">
        <tr>
          <th scope="col" className="py-1 pr-3">
            Mata uang
          </th>
          <th scope="col" className="py-1 pr-3 text-right">
            Bruto
          </th>
          <th scope="col" className="py-1 pr-3 text-right">
            Potongan
          </th>
          <th scope="col" className="py-1 text-right">
            Neto
          </th>
        </tr>
      </thead>
      <tbody className="divide-y divide-white/5">
        {totals.map((total) => (
          <tr key={total.currency} data-testid={rowTestId} data-currency={total.currency}>
            <td className="py-1 pr-3 text-slate-100">{visibleText(total.currency)}</td>
            <td className="py-1 pr-3 text-right tabular-nums" data-testid={`${cellPrefix}-gross`}>
              {formatMoney(total.gross, total.currency)}
            </td>
            <td className="py-1 pr-3 text-right tabular-nums" data-testid={`${cellPrefix}-withholding`}>
              {formatMoney(total.withholding, total.currency)}
            </td>
            <td className="py-1 text-right tabular-nums" data-testid={`${cellPrefix}-net`}>
              {formatMoney(total.net, total.currency)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The counts of an import's lines by parse status. */
export function LineCounts({ counts }: { counts: RoyaltyImport['line_counts'] }) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {PARSE_STATUSES.map((status) => (
        <div key={status} className="rounded-lg border border-white/10 bg-slate-950/40 px-3 py-2">
          <p className="text-xs text-slate-400">{PARSE_STATUS_LABELS[status]}</p>
          <p className="text-xl font-semibold text-white" data-testid={`count-${status}`}>
            {counts[status] ?? 0}
          </p>
        </div>
      ))}
    </div>
  );
}

function LineRow({ line }: { line: RoyaltyLine }) {
  return (
    <tr data-testid="line-row" data-status={line.parse_status} className="align-top">
      <td className="py-2 pr-3 tabular-nums text-slate-400">{line.row_number}</td>
      <td className="py-2 pr-3 whitespace-nowrap">{line.period_date ?? '—'}</td>
      <td className="max-w-[16rem] py-2 pr-3 break-words">
        {line.external_asset_id ? <span className="block">{visibleText(line.external_asset_id)}</span> : null}
        {line.filename ? <span className="block text-xs text-slate-400">{visibleText(line.filename)}</span> : null}
        {line.title ? <span className="block text-xs text-slate-400">{visibleText(line.title)}</span> : null}
      </td>
      <td className="py-2 pr-3 text-right tabular-nums whitespace-nowrap" data-testid="line-gross">
        {formatMoney(line.gross_amount, line.currency)}
      </td>
      <td className="py-2 pr-3 text-right tabular-nums whitespace-nowrap" data-testid="line-withholding">
        {formatMoney(line.withholding_amount, line.currency)}
      </td>
      <td className="py-2 pr-3 text-right tabular-nums whitespace-nowrap" data-testid="line-net">
        {formatMoney(line.net_amount, line.currency)}
      </td>
      <td className="py-2 pr-3 text-right tabular-nums">{line.units ?? '—'}</td>
      <td className="py-2 pr-3">
        <Chip tone={tone(PARSE_STATUS_TONES, line.parse_status)}>{visibleText(label(PARSE_STATUS_LABELS, line.parse_status))}</Chip>
        {line.error_code ? <span className="mt-1 block text-xs text-rose-200">{lineErrorText(line.error_code)}</span> : null}
      </td>
      <td className="py-2">
        {line.match_status ? (
          <Chip tone={tone(MATCH_STATUS_TONES, line.match_status)}>{visibleText(label(MATCH_STATUS_LABELS, line.match_status))}</Chip>
        ) : (
          '—'
        )}
      </td>
    </tr>
  );
}

/**
 * What an import holds (DESIGN section 5.8): its counts by status, the totals the posting request sealed, and
 * its lines in row order with what the parser made of each (amounts as the API's decimal strings, error codes
 * as fixed text, report cells as untrusted text).
 */
export function ImportPreview({ record }: { record: RoyaltyImport }) {
  const [filter, setFilter] = useState('');
  const query = useMemo(() => ({ parse_status: filter || undefined, limit: 100 }), [filter]);
  const lines = usePaginatedList<RoyaltyLine>(`/api/v1/stock/royalties/imports/${record.id}/lines`, query);

  return (
    <div className="space-y-4">
      <LineCounts counts={record.line_counts} />
      {record.totals ? (
        <section aria-label="Total per mata uang" className="rounded-lg border border-white/10 p-3">
          <p className="mb-2 text-xs text-slate-400">Total baris OK per mata uang (dihitung server saat posting diajukan)</p>
          <TotalsTable totals={record.totals} rowTestId="import-total" cellPrefix="import-total" />
        </section>
      ) : null}
      <div className="flex items-center gap-2">
        <label htmlFor="line-filter" className="text-sm text-slate-400">
          Tampilkan
        </label>
        <select id="line-filter" className={`${inputClass} w-48`} value={filter} onChange={(event) => setFilter(event.target.value)}>
          <option value="">Semua baris</option>
          {PARSE_STATUSES.map((status) => (
            <option key={status} value={status}>
              {PARSE_STATUS_LABELS[status]}
            </option>
          ))}
        </select>
      </div>
      {lines.error ? <ErrorBanner message={describeRoyaltyError(lines.error)} /> : null}
      {lines.loading ? <LoadingState label="Memuat baris…" /> : null}
      {!lines.loading && !lines.error && lines.items.length === 0 ? <EmptyState>Tidak ada baris.</EmptyState> : null}
      {lines.items.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm text-slate-100">
            <thead className="text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th scope="col" className="py-1 pr-3">
                  Baris
                </th>
                <th scope="col" className="py-1 pr-3">
                  Tanggal
                </th>
                <th scope="col" className="py-1 pr-3">
                  Aset
                </th>
                <th scope="col" className="py-1 pr-3 text-right">
                  Bruto
                </th>
                <th scope="col" className="py-1 pr-3 text-right">
                  Potongan
                </th>
                <th scope="col" className="py-1 pr-3 text-right">
                  Neto
                </th>
                <th scope="col" className="py-1 pr-3 text-right">
                  Unit
                </th>
                <th scope="col" className="py-1 pr-3">
                  Status
                </th>
                <th scope="col" className="py-1">
                  Pencocokan
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/5">
              {lines.items.map((line) => (
                <LineRow key={line.id} line={line} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {lines.nextCursor ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void lines.loadMore()} disabled={lines.loadingMore}>
          {lines.loadingMore ? 'Memuat…' : 'Muat lebih banyak baris'}
        </button>
      ) : null}
      {lines.loadMoreError ? <ErrorBanner message={describeRoyaltyError(lines.loadMoreError)} /> : null}
    </div>
  );
}
