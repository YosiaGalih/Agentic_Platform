'use client';

import { useSearchParams } from 'next/navigation';
import { useCallback, useMemo, useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { canEditStock, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { ApiError } from '@/lib/api';
import { useMe } from '@/lib/session';
import {
  describeStockError,
  platformLabel,
  RIGHTS_BLOCK_LABELS,
  SUBMISSION_STATUS_LABELS,
  SUBMISSION_STATUS_TONES,
} from '@/lib/stockFormat';
import { SUBMISSION_STATUSES, type StockSubmission, type SubmissionStatus } from '@/lib/types';

import { buttonClass, Chip, cx, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { exportPackageCsv } from './PackagePanel';
import { StockUnitSelect, useStockUnit } from './StockUnit';
import { SubmissionPanel } from './SubmissionPanel';

/** Keeps the open submission and its approval dialog in the address, for a reload or the return from a step-up. */
function rememberSelection(id: string | null, approve: boolean) {
  const url = new URL(window.location.href);
  url.searchParams.delete('id');
  url.searchParams.delete('approve');
  if (id) {
    url.searchParams.set('id', id);
    if (approve) {
      url.searchParams.set('approve', '1');
    }
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

/** One CSV per marketplace for the approved submissions loaded in the queue (the API takes one marketplace). */
const SUBMISSION_FIELD = 'submission_ids.';

/**
 * The submissions a refused CSV names (`submission_ids.<id>` field errors), with why: their status, or the
 * rights block the gate reads now. Ids the queue has not loaded are named by the id.
 */
export function blockedSubmissions(error: unknown, submissions: StockSubmission[]): { id: string; title: string; reason: string }[] {
  if (!(error instanceof ApiError)) {
    return [];
  }
  const titles = new Map(submissions.map((submission) => [submission.id, submission.item_title]));
  return error.fieldErrors
    .filter((item) => item.field.startsWith(SUBMISSION_FIELD))
    .map((item) => {
      const id = item.field.slice(SUBMISSION_FIELD.length);
      const reason =
        (RIGHTS_BLOCK_LABELS as Record<string, string>)[item.code] ?? SUBMISSION_STATUS_LABELS[item.code] ?? item.code;
      return { id, title: titles.get(id) ?? id, reason };
    });
}

function CsvExports({ submissions }: { submissions: StockSubmission[] }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const blocked = blockedSubmissions(error, submissions);
  const groups = useMemo(() => {
    const byPlatform = new Map<string, string[]>();
    for (const submission of submissions) {
      if (submission.status === 'APPROVED_TO_SUBMIT') {
        byPlatform.set(submission.platform_key, [...(byPlatform.get(submission.platform_key) ?? []), submission.id]);
      }
    }
    return [...byPlatform.entries()];
  }, [submissions]);

  if (groups.length === 0) {
    return null;
  }

  async function download(platformKey: string, ids: string[]) {
    setBusy(platformKey);
    setError(undefined);
    try {
      await exportPackageCsv(platformKey, ids);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-2" data-testid="csv-exports">
      <div className="flex flex-wrap gap-2">
        {groups.map(([platformKey, ids]) => (
          <button key={platformKey} type="button" className={buttonClass.secondary} onClick={() => void download(platformKey, ids)} disabled={busy !== null}>
            {busy === platformKey ? 'Menyiapkan CSV…' : `Unduh CSV ${platformLabel(platformKey)} (${ids.length} klip)`}
          </button>
        ))}
      </div>
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
      {blocked.length > 0 ? (
        <ul className="space-y-1 text-sm text-red-100" data-testid="csv-blocked">
          {blocked.map((entry) => (
            <li key={`${entry.id}:${entry.reason}`}>
              {visibleText(entry.title)}: {visibleText(entry.reason)}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function SubmissionRow({ submission, selected, onSelect }: { submission: StockSubmission; selected: boolean; onSelect: () => void }) {
  return (
    <li data-testid="submission-row" data-submission-id={submission.id}>
      <button
        type="button"
        onClick={onSelect}
        aria-current={selected ? 'true' : undefined}
        className={cx(
          'flex w-full flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-left hover:bg-white/5',
          selected ? 'border-violet-400/60 bg-violet-500/10' : 'border-white/10 bg-slate-950/40',
        )}
      >
        <span className="min-w-0">
          <span className="block truncate font-medium text-white">{visibleText(submission.item_title)}</span>
          <span className="mt-1 block text-xs text-slate-400">
            {platformLabel(submission.platform_key)} · {visibleText(submission.package_filename)} · diminta{' '}
            {visibleText(submission.requested_by.display_name)}, {formatDateTime(submission.requested_at)}
          </span>
        </span>
        <span className="flex flex-wrap gap-1">
          {submission.needs_takedown ? <Chip tone="danger">Perlu diturunkan</Chip> : null}
          <Chip tone={tone(SUBMISSION_STATUS_TONES, submission.status)}>{visibleText(label(SUBMISSION_STATUS_LABELS, submission.status))}</Chip>
        </span>
      </button>
    </li>
  );
}

/**
 * The submission queue of a STOCK_VIDEO unit (DESIGN section 12): per status, newest change first; the
 * selected submission opens below with its approval, package and marketplace status.
 */
export function SubmissionQueue() {
  const me = useMe();
  const searchParams = useSearchParams();
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRead);
  const [statusFilter, setStatusFilter] = useState<SubmissionStatus | ''>('READY_FOR_APPROVAL');
  const [selected, setSelected] = useState<string | null>(() => {
    const asked = searchParams.get('id');
    return asked && isUuid(asked) ? asked : null;
  });
  const [approve, setApprove] = useState(() => searchParams.get('approve') === '1');
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 100 }), [unitId, statusFilter]);
  const list = usePaginatedList<StockSubmission>(unitId ? '/api/v1/stock/submissions' : null, query);
  const reload = list.reload;

  const select = useCallback((id: string) => {
    setSelected(id);
    setApprove(false);
    rememberSelection(id, false);
  }, []);

  const onApproveChange = useCallback(
    (open: boolean) => {
      setApprove(open);
      rememberSelection(selected, open);
    },
    [selected],
  );

  if (!unitId) {
    return (
      <>
        <PageHeader title="Pengajuan marketplace" />
        <Forbidden message="Anda belum memiliki akses Stock Video di unit bisnis mana pun." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Pengajuan marketplace"
        description="Setiap klip ke marketplace disetujui Owner atau Administrator lebih dulu. Setelah disetujui, unduh file dan CSV-nya, unggah sendiri lewat portal marketplace, lalu catat statusnya di sini."
        actions={<StockUnitSelect id="submission-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <Panel
        title="Antrean"
        titleId="submission-queue-heading"
        actions={
          <>
            <label htmlFor="submission-filter-status" className="sr-only">
              Status pengajuan
            </label>
            <select
              id="submission-filter-status"
              className={`${inputClass} w-56`}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as SubmissionStatus | '')}
            >
              <option value="">Semua status</option>
              {SUBMISSION_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {SUBMISSION_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </>
        }
      >
        {list.loading ? (
          <LoadingState label="Memuat pengajuan…" />
        ) : list.error ? (
          <ErrorBanner message={describeStockError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>Tidak ada pengajuan dengan status ini.</EmptyState>
        ) : (
          <div className="space-y-3">
            {canEditStock(me, unitId) ? <CsvExports submissions={list.items} /> : null}
            <ul className="space-y-2" data-testid="submission-list">
              {list.items.map((submission) => (
                <SubmissionRow key={submission.id} submission={submission} selected={submission.id === selected} onSelect={() => select(submission.id)} />
              ))}
            </ul>
            {list.loadMoreError ? <ErrorBanner message={describeStockError(list.loadMoreError)} /> : null}
            {list.nextCursor ? (
              <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
                {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
              </button>
            ) : null}
          </div>
        )}
      </Panel>
      {selected ? (
        <SubmissionPanel key={selected} submissionId={selected} approveRequested={approve} onApproveChange={onApproveChange} onChanged={reload} />
      ) : null}
    </div>
  );
}
