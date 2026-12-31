'use client';

import Link from 'next/link';
import { useRef } from 'react';

import { formatDate, formatMonth, formatRupiah, monthsBefore } from '@/lib/clientFormat';
import { describeFinanceError, formatExactRupiah, sourceHref, sourceWords } from '@/lib/financeFormat';
import { useApiResource } from '@/lib/hooks';
import { formatMoney } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { FinanceCurrency, FinanceGrossOnly, FinanceLine, FinanceSources } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, cx, EmptyState, ErrorBanner, LoadingState } from '../ui';

/** Which figure is asked about: a line of a unit, or of the whole company (`unitId` null), in a month. */
export interface AskedFigure {
  line: string;
  title: string;
  month: string;
  unitId: string | null;
}

export const isBelowZero = (amount: string) => amount.startsWith('-');

export function Amount({ value, strong = false }: { value: string; strong?: boolean }) {
  return <span className={cx('tabular-nums', isBelowZero(value) ? 'text-rose-200' : strong ? 'text-white' : 'text-slate-100', strong && 'font-semibold')}>{formatRupiah(value)}</span>;
}

/** An amount that opens the rows it was added up from, for who may see them. */
export function AskedAmount({ figure, amount, open, onAsk }: { figure: AskedFigure; amount: string; open: boolean; onAsk: (figure: AskedFigure) => void }) {
  if (!open) {
    return <Amount value={amount} />;
  }
  return (
    <button type="button" className="underline decoration-dotted underline-offset-4 hover:decoration-solid" aria-label={`Lihat asal angka ${figure.title}, ${formatRupiah(amount)}`} onClick={() => onAsk(figure)}>
      <Amount value={amount} />
    </button>
  );
}

/** The lines of a unit beside the month before. What each one counts stands under its name. */
export function LineTable({
  caption,
  lines,
  month,
  unitId,
  totals,
  onAsk,
}: {
  caption: string;
  lines: readonly FinanceLine[];
  month: string;
  unitId: string;
  totals: readonly { label: string; amount: string; previous: string }[];
  onAsk: (figure: AskedFigure) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th scope="col" className="py-1 pr-3 font-medium">
              Baris
            </th>
            <th scope="col" className="whitespace-nowrap py-1 pl-3 text-right font-medium">
              {formatMonth(month)}
            </th>
            <th scope="col" className="hidden whitespace-nowrap py-1 pl-3 text-right font-medium sm:table-cell">
              {formatMonth(monthsBefore(month, 1))}
            </th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => (
            <tr key={line.key} className="border-t border-white/5 align-top" data-testid="finance-line" data-line={line.key}>
              <th scope="row" className="py-2 pr-3 font-normal">
                <span className="block text-slate-100">{visibleText(line.title)}</span>
                <span className="block text-xs text-slate-500">{visibleText(line.basis)}</span>
              </th>
              <td className="whitespace-nowrap py-2 pl-3 text-right">
                <AskedAmount figure={{ line: line.key, title: line.title, month, unitId }} amount={line.amount} open={line.sources && line.amount !== '0'} onAsk={onAsk} />
              </td>
              <td className="hidden whitespace-nowrap py-2 pl-3 text-right text-slate-400 sm:table-cell">{formatRupiah(line.previous)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          {totals.map((total) => (
            <tr key={total.label} className="border-t border-white/20" data-testid="finance-total">
              <th scope="row" className="py-2 pr-3 font-semibold text-white">
                {total.label}
                <span className="block text-xs font-normal text-slate-500 sm:hidden">{`${formatMonth(monthsBefore(month, 1))}: ${formatRupiah(total.previous)}`}</span>
              </th>
              <td className="whitespace-nowrap py-2 pl-3 text-right">
                <Amount value={total.amount} strong />
              </td>
              <td className="hidden whitespace-nowrap py-2 pl-3 text-right text-slate-400 sm:table-cell">{formatRupiah(total.previous)}</td>
            </tr>
          ))}
        </tfoot>
      </table>
    </div>
  );
}

/** Royalties in other money, or money nobody recorded the arrival of: named, never added. */
export function Currencies({ rows, what }: { rows: readonly FinanceCurrency[]; what: string }) {
  const known = rows.flatMap((row) => (row.amount === null ? [] : [moneyOf(row.amount, row.currency)]));
  if (known.length === 0) {
    return null;
  }
  return <p className="text-sm text-slate-300" data-testid="finance-currencies">{`${what}: ${known.join(', ')}.`}</p>;
}

const moneyOf = (amount: string, currency: string) => (currency === 'IDR' ? formatExactRupiah(amount) : formatMoney(amount, currency));

/** Royalty lines that only have a gross amount: what arrives of it nobody knows, so it is in no figure and not zero. */
export function WithoutNet({ rows }: { rows: readonly FinanceGrossOnly[] }) {
  if (rows.length === 0) {
    return null;
  }
  return (
    <p className="text-sm text-amber-200" data-testid="finance-without-net">
      {`Belum dihitung: ${rows.map((row) => `${row.lines} baris royalti hanya punya nilai kotor, ${moneyOf(row.gross, row.currency)}`).join('; ')}.`}
    </p>
  );
}

/** The rows one figure was added up from (`GET /finance/sources`), each a way to its own page. */
export function SourcesDialog({ figure, onClose }: { figure: AskedFigure; onClose: () => void }) {
  const me = useMe();
  const close = useRef<HTMLButtonElement>(null);
  const found = useApiResource<FinanceSources>('/api/v1/finance/sources', {
    line: figure.line,
    month: figure.month,
    business_unit_id: figure.unitId ?? undefined,
    company: figure.unitId === null ? true : undefined,
  });
  return (
    <QuoteDialog title={`${visibleText(figure.title)}, ${formatMonth(figure.month)}`} testId="finance-sources" busy={false} onCancel={onClose} cancelButton={close}>
      {() => (
        <>
          {found.error ? <ErrorBanner message={describeFinanceError(found.error)} /> : null}
          {found.loading ? <LoadingState label="Memuat asal angka…" /> : null}
          {found.data ? (
            <>
              <p className="text-sm text-slate-300">
                {visibleText(found.data.basis)} Jumlahnya <Amount value={found.data.amount} strong />.
              </p>
              {found.data.items.length === 0 ? <EmptyState>Tidak ada catatan.</EmptyState> : null}
              <ul className="divide-y divide-white/5 text-sm">
                {found.data.items.map((row, index) => {
                  const href = sourceHref(me, row);
                  const { name, detail } = sourceWords(row);
                  return (
                    <li key={`${row.id}:${index}`} className="flex items-start justify-between gap-3 py-2" data-testid="finance-source">
                      <div className="min-w-0">
                        {href === null ? (
                          <span className="break-words text-slate-100">{name}</span>
                        ) : (
                          <Link href={href} className="break-words text-violet-300 hover:underline">
                            {name}
                          </Link>
                        )}
                        <span className="block break-words text-xs text-slate-400">{[formatDate(row.day), detail].filter(Boolean).join(' · ')}</span>
                      </div>
                      <span className={cx('whitespace-nowrap tabular-nums', isBelowZero(row.amount) ? 'text-rose-200' : 'text-slate-100')}>{formatExactRupiah(row.amount)}</span>
                    </li>
                  );
                })}
              </ul>
              {found.data.truncated ? <p className="text-xs text-slate-500">Hanya 500 catatan terbaru yang tampil; jumlahnya tetap menghitung semuanya.</p> : null}
            </>
          ) : null}
          <div className="flex justify-end">
            <button ref={close} type="button" className={buttonClass.secondary} onClick={onClose}>
              Tutup
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}
