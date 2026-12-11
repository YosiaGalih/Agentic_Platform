'use client';

import Link from 'next/link';
import { useState } from 'react';

import { describeApiError } from '@/lib/api';
import { formatUsd, RUN_STATUS_FILTERS, runModeLabel, runStatusLabel, runStatusTone } from '@/lib/agentFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { businessUnitName } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { AgentRun, RunStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, inputClass, LoadingState } from '../ui';

/** Agent runs the user may read, newest first; optionally limited to one business unit or one task. */
export function RunsList({
  businessUnitId,
  taskId,
  limit = 20,
  showFilter = true,
}: {
  businessUnitId?: string;
  taskId?: string;
  limit?: number;
  showFilter?: boolean;
}) {
  const me = useMe();
  const [status, setStatus] = useState<RunStatus | ''>('');
  const list = usePaginatedList<AgentRun>('/api/v1/agent-runs', {
    business_unit_id: businessUnitId,
    task_id: taskId,
    status: status || undefined,
    limit,
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-end gap-2">
        {showFilter ? (
          <>
            <label htmlFor="run-status-filter" className="sr-only">
              Filter status run
            </label>
            <select
              id="run-status-filter"
              className={`${inputClass} w-56`}
              value={status}
              onChange={(event) => setStatus(event.target.value as RunStatus | '')}
            >
              <option value="">Semua status</option>
              {RUN_STATUS_FILTERS.map((value) => (
                <option key={value} value={value}>
                  {runStatusLabel(value)}
                </option>
              ))}
            </select>
          </>
        ) : null}
        <button type="button" className={buttonClass.secondary} onClick={list.reload}>
          Muat ulang
        </button>
      </div>
      {list.loading ? (
        <LoadingState label="Memuat run…" />
      ) : list.error ? (
        <ErrorBanner message={describeApiError(list.error)} />
      ) : list.items.length === 0 ? (
        <EmptyState>Belum ada run agent.</EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Daftar run agent</caption>
            <thead className="text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th scope="col" className="py-2 pr-4">Task</th>
                <th scope="col" className="py-2 pr-4">Status</th>
                <th scope="col" className="py-2 pr-4">Mode</th>
                {taskId ? null : (
                  <th scope="col" className="py-2 pr-4">Unit</th>
                )}
                <th scope="col" className="py-2 pr-4">Diminta oleh</th>
                <th scope="col" className="py-2 pr-4 text-right">Biaya</th>
                <th scope="col" className="py-2 pr-4">Dibuat</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/5" data-testid="run-rows">
              {list.items.map((run) => (
                <tr key={run.id} data-run-id={run.id}>
                  <td className="max-w-xs py-3 pr-4">
                    <Link
                      href={`/agents/runs/${run.id}`}
                      className="block truncate font-medium text-white underline-offset-2 hover:underline"
                    >
                      {visibleText(run.task_title)}
                    </Link>
                  </td>
                  <td className="py-3 pr-4">
                    <Chip tone={runStatusTone(run.status)}>{runStatusLabel(run.status)}</Chip>
                  </td>
                  <td className="py-3 pr-4 text-slate-300">{runModeLabel(run.mode)}</td>
                  {taskId ? null : (
                    <td className="py-3 pr-4 text-slate-300">{businessUnitName(me, run.business_unit_id)}</td>
                  )}
                  <td className="py-3 pr-4 text-slate-300">{run.requested_by.display_name}</td>
                  <td className="py-3 pr-4 text-right font-mono text-slate-300">{formatUsd(run.cost_usd)}</td>
                  <td className="py-3 pr-4 text-slate-400">{formatDateTime(run.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.loadMoreError ? <ErrorBanner message={describeApiError(list.loadMoreError)} /> : null}
      {list.nextCursor ? (
        <div className="flex justify-center">
          <button
            type="button"
            className={buttonClass.secondary}
            onClick={() => void list.loadMore()}
            disabled={list.loadingMore}
          >
            {list.loadingMore ? 'Memuat…' : 'Muat lagi'}
          </button>
        </div>
      ) : null}
    </div>
  );
}
