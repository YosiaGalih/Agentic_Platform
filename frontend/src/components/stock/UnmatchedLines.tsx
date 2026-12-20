'use client';

import { useId, useMemo, useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { describeRoyaltyError, formatMoney } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import type { RoyaltyImport, RoyaltyLine, StockSubmission } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, inputClass, LoadingState, SuccessBanner } from '../ui';

type Page = { items: StockSubmission[]; next_cursor: string | null };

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
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[16rem] flex-1">
          <label htmlFor={id} className="sr-only">
            Pengajuan untuk baris {line.row_number}
          </label>
          <select id={id} className={inputClass} value={choice} onChange={(event) => setChoice(event.target.value)}>
            <option value="">Pilih pengajuan…</option>
            {submissions.map((submission) => (
              <option key={submission.id} value={submission.id}>
                {visibleText(submission.item_title)} — {visibleText(submission.external_asset_id ?? submission.package_filename)}
              </option>
            ))}
          </select>
        </div>
        <button type="button" className={buttonClass.secondary} onClick={() => void match()} disabled={busy || !choice}>
          {busy ? 'Menyimpan…' : 'Cocokkan'}
        </button>
      </div>
      {error ? <ErrorBanner message={describeRoyaltyError(error)} /> : null}
    </li>
  );
}

/**
 * The OK lines of a posted import that matched no submission (DESIGN section 5.8): each can be matched by hand
 * to a submission of the same marketplace the marketplace accepted (or that was taken down since), shown by
 * item and marketplace id. The API checks the line, the marketplace and the submission again, and audits it.
 */
export function UnmatchedLines({ record, onMatched }: { record: RoyaltyImport; onMatched: () => void }) {
  const query = useMemo(() => ({ match_status: 'UNMATCHED', parse_status: 'OK', limit: 100 }), []);
  const lines = usePaginatedList<RoyaltyLine>(`/api/v1/stock/royalties/imports/${record.id}/lines`, query);
  const scope = { business_unit_id: record.business_unit_id, platform_key: record.platform_key, limit: 100 };
  const accepted = useApiResource<Page>('/api/v1/stock/submissions', { ...scope, status: 'ACCEPTED' });
  const removed = useApiResource<Page>('/api/v1/stock/submissions', { ...scope, status: 'REMOVED' });
  const [message, setMessage] = useState<string | null>(null);
  const submissions = [...(accepted.data?.items ?? []), ...(removed.data?.items ?? [])];
  const lookupError = accepted.error ?? removed.error;

  return (
    <div className="space-y-3" data-testid="unmatched-lines">
      {message ? <SuccessBanner message={message} /> : null}
      {lines.error ? <ErrorBanner message={describeRoyaltyError(lines.error)} /> : null}
      {lookupError ? <ErrorBanner message={describeRoyaltyError(lookupError)} /> : null}
      {lines.loading ? <LoadingState label="Memuat baris…" /> : null}
      {!lines.loading && !lines.error && lines.items.length === 0 ? <EmptyState>Semua baris sudah dicocokkan.</EmptyState> : null}
      {lines.items.length > 0 ? (
        <ul className="divide-y divide-white/5 rounded-lg border border-white/10">
          {lines.items.map((line) => (
            <MatchRow
              key={line.id}
              line={line}
              submissions={submissions}
              onMatched={(matched) => {
                lines.update((entry) => (entry.id === matched.id ? null : entry));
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
