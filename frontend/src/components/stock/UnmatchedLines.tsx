'use client';

import { useId, useMemo, useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { describeRoyaltyError, formatMoney, MATCH_STATUS_LABELS } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import type { RoyaltyImport, RoyaltyLine, StockSubmission } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, inputClass, labelClass, LoadingState, SuccessBanner } from '../ui';

type Page = { items: StockSubmission[]; next_cursor: string | null };

/** Which OK lines the panel lists: the unmatched ones, or every one so a match can be replaced. */
type Scope = 'UNMATCHED' | 'ALL';

function submissionLabel(submission: StockSubmission): string {
  return `${visibleText(submission.item_title)} — ${visibleText(submission.external_asset_id ?? submission.package_filename)}`;
}

function MatchRow({
  line,
  submissions,
  onMatched,
}: {
  line: RoyaltyLine;
  submissions: StockSubmission[];
  onMatched: (line: RoyaltyLine) => void;
}) {
  const id = useId();
  const [choice, setChoice] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const matchedAlready = line.match_status === 'MATCHED' || line.match_status === 'MANUAL';
  const matchedTo = submissions.find((submission) => submission.id === line.submission_id);
  const current = matchedAlready
    ? `${MATCH_STATUS_LABELS[line.match_status ?? ''] ?? ''}: ${matchedTo ? submissionLabel(matchedTo) : 'pengajuan yang tidak ada di daftar ini'}`
    : null;

  async function match() {
    setBusy(true);
    setError(undefined);
    try {
      onMatched(await api.post<RoyaltyLine>(`/api/v1/stock/royalties/lines/${line.id}/match`, { submission_id: choice }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 px-3 py-3" data-testid="unmatched-line">
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
        <p className="min-w-0 break-words text-slate-100">
          Baris {line.row_number}
          {line.external_asset_id ? <> · ID {visibleText(line.external_asset_id)}</> : null}
          {line.filename ? <> · {visibleText(line.filename)}</> : null}
          {line.title ? <> · {visibleText(line.title)}</> : null}
        </p>
        <p className="tabular-nums text-slate-300">
          {line.period_date ?? '—'} · neto {formatMoney(line.net_amount, line.currency)} · bruto {formatMoney(line.gross_amount, line.currency)}
        </p>
      </div>
      {current ? <p className="text-xs text-slate-400">{current}</p> : null}
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[16rem] flex-1">
          <label htmlFor={id} className="sr-only">
            Pengajuan untuk baris {line.row_number}
          </label>
          <select id={id} className={inputClass} value={choice} onChange={(event) => setChoice(event.target.value)}>
            <option value="">Pilih pengajuan…</option>
            {submissions.map((submission) => (
              <option key={submission.id} value={submission.id}>
                {submissionLabel(submission)}
              </option>
            ))}
          </select>
        </div>
        <button type="button" className={buttonClass.secondary} onClick={() => void match()} disabled={busy || !choice}>
          {busy ? 'Menyimpan…' : matchedAlready ? 'Ganti kecocokan' : 'Cocokkan'}
        </button>
      </div>
      {error ? <ErrorBanner message={describeRoyaltyError(error)} /> : null}
    </li>
  );
}

/**
 * The OK lines of a posted import that matched no submission (DESIGN section 5.8): each can be matched by hand
 * to a submission of the same marketplace the marketplace accepted (or that was taken down since), shown by
 * item and marketplace id. "Semua baris OK" lists the matched lines too, so a wrong match (automatic or by
 * hand) can be replaced. The API checks the line, the marketplace and the submission again, and audits it.
 */
export function UnmatchedLines({ record, onMatched }: { record: RoyaltyImport; onMatched: () => void }) {
  const scopeId = useId();
  const [shown, setShown] = useState<Scope>('UNMATCHED');
  const query = useMemo(
    () => (shown === 'UNMATCHED' ? { match_status: 'UNMATCHED', parse_status: 'OK', limit: 100 } : { parse_status: 'OK', limit: 100 }),
    [shown],
  );
  const lines = usePaginatedList<RoyaltyLine>(`/api/v1/stock/royalties/imports/${record.id}/lines`, query);
  const scope = { business_unit_id: record.business_unit_id, platform_key: record.platform_key, limit: 100 };
  const accepted = useApiResource<Page>('/api/v1/stock/submissions', { ...scope, status: 'ACCEPTED' });
  const removed = useApiResource<Page>('/api/v1/stock/submissions', { ...scope, status: 'REMOVED' });
  const [message, setMessage] = useState<string | null>(null);
  const submissions = [...(accepted.data?.items ?? []), ...(removed.data?.items ?? [])];
  const lookupError = accepted.error ?? removed.error;

  return (
    <div className="space-y-3" data-testid="unmatched-lines">
      <div className="max-w-xs">
        <label htmlFor={scopeId} className={labelClass}>
          Tampilkan baris
        </label>
        <select id={scopeId} className={inputClass} value={shown} onChange={(event) => setShown(event.target.value as Scope)}>
          <option value="UNMATCHED">Belum dicocokkan</option>
          <option value="ALL">Semua baris OK</option>
        </select>
      </div>
      {message ? <SuccessBanner message={message} /> : null}
      {lines.error ? <ErrorBanner message={describeRoyaltyError(lines.error)} /> : null}
      {lookupError ? <ErrorBanner message={describeRoyaltyError(lookupError)} /> : null}
      {lines.loading ? <LoadingState label="Memuat baris…" /> : null}
      {!lines.loading && !lines.error && lines.items.length === 0 ? (
        <EmptyState>{shown === 'UNMATCHED' ? 'Semua baris sudah dicocokkan.' : 'Tidak ada baris OK.'}</EmptyState>
      ) : null}
      {lines.items.length > 0 ? (
        <ul className="divide-y divide-white/5 rounded-lg border border-white/10">
          {lines.items.map((line) => (
            <MatchRow
              key={line.id}
              line={line}
              submissions={submissions}
              onMatched={(matched) => {
                lines.update((entry) => (entry.id !== matched.id ? entry : shown === 'UNMATCHED' ? null : matched));
                setMessage(`Baris ${matched.row_number} dicocokkan.`);
                onMatched();
              }}
            />
          ))}
        </ul>
      ) : null}
      {lines.nextCursor ? (
        <button type="button" className={buttonClass.secondary} onClick={() => void lines.loadMore()} disabled={lines.loadingMore}>
          {lines.loadingMore ? 'Memuat…' : 'Muat lebih banyak baris'}
        </button>
      ) : null}
    </div>
  );
}
