'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api } from '@/lib/api';
import { label } from '@/lib/assetFormat';
import { CLOSED_TASK_STATUSES, TASK_STATUS_LABELS } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { hasInBu, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { describeStockError } from '@/lib/stockFormat';
import type { StockItemDetail, Task } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass, LoadingState } from '../ui';

const TASK_QUERY_LIMIT = 100;

/** The linked task: its title links to the task page when the user may read tasks in the item's unit. */
function LinkedTask({ taskId, canReadTasks }: { taskId: string; canReadTasks: boolean }) {
  const task = useApiResource<Task>(canReadTasks ? `/api/v1/tasks/${taskId}` : null);
  if (!canReadTasks) {
    return <p className="text-sm text-slate-300">Terhubung ke sebuah task.</p>;
  }
  if (task.loading) {
    return <LoadingState label="Memuat task…" />;
  }
  return (
    <p className="text-sm text-slate-300">
      Terhubung ke{' '}
      <Link href={`/tasks/${taskId}`} className="text-violet-200 underline underline-offset-2 hover:text-white">
        {task.data ? visibleText(task.data.title) : 'task'}
      </Link>
      {task.data ? ` (${visibleText(label(TASK_STATUS_LABELS, task.data.status))})` : null}
    </p>
  );
}

/**
 * The item's task in Office (DESIGN section 5.1): an editor of the item links an open task of the item's unit
 * later, or unlinks it. The API checks the task's unit and the item's version again.
 */
export function ItemTask({
  item,
  canEdit,
  onSaved,
}: {
  item: StockItemDetail;
  canEdit: boolean;
  onSaved: (item: StockItemDetail) => void;
}) {
  const me = useMe();
  const canReadTasks = hasInBu(me, PERMISSIONS.tasksRead, item.business_unit_id);
  const picking = canEdit && canReadTasks;
  const tasks = usePaginatedList<Task>(picking ? '/api/v1/tasks' : null, {
    business_unit_id: item.business_unit_id,
    limit: TASK_QUERY_LIMIT,
  });
  const [taskId, setTaskId] = useState(item.task_id ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  // Closed tasks take no new work; the linked one stays listed so the picker shows the current link.
  const offered = tasks.items.filter((task) => !CLOSED_TASK_STATUSES.has(task.status) || task.id === item.task_id);

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      onSaved(
        await api.put<StockItemDetail>(`/api/v1/stock/items/${item.id}/task`, {
          expected_version: item.version,
          task_id: taskId || null,
        }),
      );
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3" data-testid="item-task">
      {item.task_id ? (
        <LinkedTask taskId={item.task_id} canReadTasks={canReadTasks} />
      ) : (
        <p className="text-sm text-slate-400">Belum terhubung ke task.</p>
      )}
      {canEdit && !canReadTasks ? (
        <p className="text-sm text-slate-400">Menghubungkan task membutuhkan izin membaca task di unit bisnis ini.</p>
      ) : null}
      {picking ? (
        <div className="space-y-2">
          <label htmlFor={`item-task-${item.id}`} className={labelClass}>
            Task
          </label>
          <select
            id={`item-task-${item.id}`}
            className={inputClass}
            value={taskId}
            onChange={(event) => setTaskId(event.target.value)}
            disabled={tasks.loading || busy}
          >
            <option value="">{tasks.loading ? 'Memuat task…' : 'Tanpa task'}</option>
            {offered.map((task) => (
              <option key={task.id} value={task.id}>
                {visibleText(task.title)} ({visibleText(label(TASK_STATUS_LABELS, task.status))})
              </option>
            ))}
          </select>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={buttonClass.primary}
              onClick={() => void save()}
              disabled={busy || tasks.loading || taskId === (item.task_id ?? '')}
            >
              {busy ? 'Menyimpan…' : 'Simpan task'}
            </button>
            {tasks.nextCursor ? (
              <button type="button" className={buttonClass.secondary} onClick={() => void tasks.loadMore()} disabled={tasks.loadingMore}>
                {tasks.loadingMore ? 'Memuat…' : 'Muat task lainnya'}
              </button>
            ) : null}
          </div>
          {tasks.error ? <ErrorBanner message={describeStockError(tasks.error)} /> : null}
          {tasks.loadMoreError ? <ErrorBanner message={describeStockError(tasks.loadMoreError)} /> : null}
        </div>
      ) : null}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </div>
  );
}
