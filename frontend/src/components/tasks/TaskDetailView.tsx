'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';

import { api, ApiError, describeApiError, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import {
  CLOSED_TASK_STATUSES,
  formatDateTime,
  isoToLocalDateTime,
  localDateTimeToIso,
  TASK_STATUS_LABELS,
  TASK_STATUS_TONES,
  TASK_TRANSITIONS,
} from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { businessUnitName, canKopi, canReadClientSummary, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import type { Task, TaskStatus } from '@/lib/types';

import { RunsList } from '../agents/RunsList';
import { TaskDrafts, useTaskDrafts } from '../agents/TaskDrafts';
import { ClientTaskPanels } from '../clients/ClientTaskPanel';
import { KopiTaskPanel } from '../kopi/KopiTaskPanel';
import { NeedsAi } from '../NeedsAi';
import { StartRunForm } from '../agents/StartRunForm';
import {
  buttonClass,
  Chip,
  ErrorBanner,
  FieldHint,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
  SuccessBanner,
} from '../ui';

function isVersionConflict(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'VERSION_CONFLICT';
}

/** Sends only the fields that changed, always with the version the user was looking at. */
function EditTaskForm({ task, onSaved }: { task: Task; onSaved: (task: Task) => void }) {
  const [title, setTitle] = useState(task.title);
  const [description, setDescription] = useState(task.description ?? '');
  const [priority, setPriority] = useState(task.priority);
  const [dueAt, setDueAt] = useState(isoToLocalDateTime(task.due_at));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [saved, setSaved] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const changes: Record<string, unknown> = {};
    if (title !== task.title) changes.title = title;
    if (description !== (task.description ?? '')) changes.description = description.trim() ? description : null;
    if (priority !== task.priority) changes.priority = priority;
    if (dueAt !== isoToLocalDateTime(task.due_at)) changes.due_at = localDateTimeToIso(dueAt);
    if (Object.keys(changes).length === 0) {
      setSaved(false);
      setError(undefined);
      return;
    }
    setBusy(true);
    setError(undefined);
    setSaved(false);
    try {
      onSaved(await api.patch<Task>(`/api/v1/tasks/${task.id}`, { expected_version: task.version, ...changes }));
      setSaved(true);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const fieldErrors = fieldErrorsByName(error);
  return (
    <form className="grid gap-4 md:grid-cols-2" onSubmit={submit} noValidate data-testid="edit-task">
      <div className="md:col-span-2">
        <label htmlFor="edit-title" className={labelClass}>
          Judul
        </label>
        <input
          id="edit-title"
          className={inputClass}
          value={title}
          maxLength={240}
          onChange={(event) => setTitle(event.target.value)}
          aria-describedby={fieldErrors.title ? 'edit-title-error' : undefined}
        />
        <FieldHint id="edit-title-error" error={fieldErrorText(fieldErrors.title)} />
      </div>
      <div className="md:col-span-2">
        <label htmlFor="edit-description" className={labelClass}>
          Deskripsi
        </label>
        <textarea
          id="edit-description"
          className={`${inputClass} min-h-24`}
          value={description}
          maxLength={10000}
          onChange={(event) => setDescription(event.target.value)}
          aria-describedby={fieldErrors.description ? 'edit-description-error' : undefined}
        />
        <FieldHint id="edit-description-error" error={fieldErrorText(fieldErrors.description)} />
      </div>
      <div>
        <label htmlFor="edit-priority" className={labelClass}>
          Prioritas (1 = tertinggi)
        </label>
        <select
          id="edit-priority"
          className={inputClass}
          value={priority}
          onChange={(event) => setPriority(Number(event.target.value))}
        >
          {[1, 2, 3, 4, 5].map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor="edit-due" className={labelClass}>
          Tenggat
        </label>
        <input
          id="edit-due"
          type="datetime-local"
          className={inputClass}
          value={dueAt}
          onChange={(event) => setDueAt(event.target.value)}
        />
        <FieldHint id="edit-due-error" error={fieldErrorText(fieldErrors.due_at)} />
      </div>
      <div className="flex justify-end md:col-span-2">
        <button type="submit" className={buttonClass.primary} disabled={busy || !title.trim()}>
          {busy ? 'Menyimpan…' : 'Simpan perubahan'}
        </button>
      </div>
      <div className="space-y-2 md:col-span-2">
        {error && !isVersionConflict(error) && Object.keys(fieldErrors).length === 0 ? (
          <ErrorBanner message={describeApiError(error)} />
        ) : null}
        {isVersionConflict(error) ? <ErrorBanner message={describeApiError(error)} /> : null}
        {saved ? <SuccessBanner message="Perubahan tersimpan." /> : null}
      </div>
    </form>
  );
}

function StatusActions({ task, onSaved }: { task: Task; onSaved: (task: Task) => void }) {
  const [busy, setBusy] = useState<TaskStatus | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const targets = TASK_TRANSITIONS[task.status] ?? [];

  async function move(status: TaskStatus) {
    setBusy(status);
    setError(undefined);
    try {
      onSaved(await api.patch<Task>(`/api/v1/tasks/${task.id}`, { expected_version: task.version, status }));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  if (targets.length === 0) {
    return <p className="text-sm text-slate-400">Task ini sudah final; statusnya tidak dapat diubah lagi.</p>;
  }
  return (
    <div className="space-y-2" data-testid="status-actions">
      <div className="flex flex-wrap gap-2">
        {targets.map((status) => (
          <button
            key={status}
            type="button"
            className={CLOSED_TASK_STATUSES.has(status) ? buttonClass.danger : buttonClass.secondary}
            onClick={() => void move(status)}
            disabled={busy !== null}
          >
            {busy === status ? 'Memproses…' : `Ubah ke ${TASK_STATUS_LABELS[status]}`}
          </button>
        ))}
      </div>
      <p className="text-xs text-slate-500">Menutup task (Selesai/Gagal/Dibatalkan) membatalkan run agent yang masih aktif.</p>
      {error ? <ErrorBanner message={describeApiError(error)} /> : null}
    </div>
  );
}

export function TaskDetailView({ taskId }: { taskId: string }) {
  const me = useMe();
  const { hasInBu } = useSession();
  const valid = isUuid(taskId);
  const resource = useApiResource<Task>(valid ? `/api/v1/tasks/${taskId}` : null, undefined, { keepPreviousData: true });
  const [override, setOverride] = useState<Task | null>(null);
  // The newest of: the loaded task, or the one returned by the last successful edit.
  const task = override && (!resource.data || override.version >= resource.data.version) ? override : resource.data;
  const canReadRuns = Boolean(task && hasInBu(PERMISSIONS.agentRunsRead, task.business_unit_id));
  const drafts = useTaskDrafts(task && canReadRuns ? task.id : null);

  if (!valid) {
    return (
      <>
        <PageHeader title="Detail task" />
        <ErrorBanner message="Data tidak ditemukan." />
      </>
    );
  }
  if (resource.loading && !task) {
    return <LoadingState label="Memuat task…" />;
  }
  if (!task) {
    return (
      <>
        <PageHeader title="Detail task" />
        <ErrorBanner message={describeApiError(resource.error)} />
      </>
    );
  }

  const unit = task.business_unit_id;
  const canUpdate = hasInBu(PERMISSIONS.tasksUpdate, unit);
  const canStartRun = hasInBu(PERMISSIONS.agentRunsCreate, unit) && !CLOSED_TASK_STATUSES.has(task.status);
  // Client Services tasks only, for people who see client names in that unit (docs/phase-4/DESIGN.md section 10).
  const showClient = canReadClientSummary(me, unit);
  // Kopi tasks only, for readers of costs (HPP previews) or reports (daily summaries) there (docs/phase-5 section 10).
  const canKopiCosts = canKopi(me, PERMISSIONS.kopiCostsRead, unit);
  const canKopiReports = canKopi(me, PERMISSIONS.kopiReportsRead, unit);
  const saved = (updated: Task) => setOverride(updated);

  return (
    <div className="space-y-6">
      <PageHeader
        title={task.title}
        description={
          <>
            {businessUnitName(me, unit)} · dibuat oleh {task.requested_by.display_name}, {formatDateTime(task.created_at)} ·
            versi {task.version}
          </>
        }
        actions={
          <div className="flex items-center gap-2">
            <Chip tone={TASK_STATUS_TONES[task.status]}>
              <span data-testid="task-status">{TASK_STATUS_LABELS[task.status] ?? task.status}</span>
            </Chip>
            <Link href="/tasks" className={buttonClass.secondary}>
              Semua task
            </Link>
          </div>
        }
      />

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Detail" titleId="task-detail-heading">
          <dl className="space-y-2 text-sm">
            <div>
              <dt className="text-xs uppercase tracking-wide text-slate-400">Deskripsi</dt>
              <dd className="whitespace-pre-wrap text-slate-200">{task.description ? visibleText(task.description) : '—'}</dd>
            </div>
            <div className="flex gap-6">
              <div>
                <dt className="text-xs uppercase tracking-wide text-slate-400">Prioritas</dt>
                <dd className="text-slate-200">{task.priority}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wide text-slate-400">Tenggat</dt>
                <dd className="text-slate-200">{formatDateTime(task.due_at)}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wide text-slate-400">Diperbarui</dt>
                <dd className="text-slate-200">{formatDateTime(task.updated_at)}</dd>
              </div>
            </div>
          </dl>
        </Panel>

        <Panel title="AI Orchestrator" titleId="task-agent-heading">
          {canStartRun ? (
            <NeedsAi>
              <StartRunForm taskId={task.id} />
            </NeedsAi>
          ) : (
            <p className="text-sm text-slate-400">
              {CLOSED_TASK_STATUSES.has(task.status)
                ? 'Task sudah ditutup; agent tidak dapat dijalankan.'
                : 'Anda tidak memiliki izin untuk menjalankan agent di unit ini.'}
            </p>
          )}
        </Panel>
      </div>

      {canUpdate ? (
        <div className="grid gap-4 xl:grid-cols-2">
          <Panel title="Ubah task" titleId="task-edit-heading">
            {/* Re-mounted per version so the form starts from the saved values. */}
            <EditTaskForm key={task.version} task={task} onSaved={saved} />
          </Panel>
          <Panel title="Status" titleId="task-status-heading">
            <StatusActions key={task.version} task={task} onSaved={saved} />
            {resource.error ? null : (
              <button type="button" className={`${buttonClass.ghost} mt-3`} onClick={resource.reload}>
                Muat ulang task
              </button>
            )}
          </Panel>
        </div>
      ) : null}

      {showClient ? <ClientTaskPanels taskId={task.id} unitId={unit} ratings={drafts} /> : null}
      {canKopiCosts || canKopiReports ? (
        <KopiTaskPanel taskId={task.id} canCompute={canKopiCosts} canFill={canKopiReports} ratings={drafts} />
      ) : null}

      <TaskDrafts drafts={drafts} />

      {canReadRuns ? (
        <Panel title="Run agent untuk task ini" titleId="task-runs-heading">
          <RunsList taskId={task.id} showFilter={false} limit={10} />
        </Panel>
      ) : null}
    </div>
  );
}
