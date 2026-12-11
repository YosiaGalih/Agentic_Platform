'use client';

import { useState, type FormEvent } from 'react';

import { api, describeApiError, fieldErrorsByName } from '@/lib/api';
import { useBusinessUnit } from '@/lib/businessUnit';
import { formatDateTime, localDateTimeToIso, TASK_STATUS_LABELS, TASK_STATUS_TONES } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { useMe, useSession } from '@/lib/session';
import { TASK_STATUSES, type Task, type TaskStatus } from '@/lib/types';

import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  FieldHint,
  Forbidden,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
  SuccessBanner,
} from '../ui';

const FIELD_ERROR_TEXT: Record<string, string> = {
  missing: 'Wajib diisi.',
  string_too_long: 'Terlalu panjang.',
  string_too_short: 'Terlalu pendek.',
  string_pattern_mismatch: 'Format tidak valid.',
  extra_forbidden: 'Field tidak diizinkan.',
  less_than_equal: 'Nilai terlalu besar.',
  greater_than_equal: 'Nilai terlalu kecil.',
};

function fieldErrorText(code: string | undefined): string | undefined {
  if (!code) {
    return undefined;
  }
  return FIELD_ERROR_TEXT[code] ?? 'Nilai tidak valid.';
}

function CreateTaskForm({ onCreated }: { onCreated: (task: Task) => void }) {
  const { busWith } = useSession();
  const creatableUnits = busWith(PERMISSIONS.tasksCreate);
  const [businessUnitId, setBusinessUnitId] = useState<string>(creatableUnits[0]?.id ?? '');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [priority, setPriority] = useState(3);
  const [dueAt, setDueAt] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [success, setSuccess] = useState<string | null>(null);

  if (creatableUnits.length === 0) {
    return null;
  }

  const fieldErrors = fieldErrorsByName(error);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(undefined);
    setSuccess(null);
    try {
      const body: Record<string, unknown> = {
        business_unit_id: businessUnitId,
        title,
        task_type: 'GENERAL',
        priority,
      };
      if (description.trim()) {
        body.description = description;
      }
      const due = localDateTimeToIso(dueAt);
      if (due) {
        body.due_at = due;
      }
      const task = await api.post<Task>('/api/v1/tasks', body);
      onCreated(task);
      setTitle('');
      setDescription('');
      setPriority(3);
      setDueAt('');
      setSuccess('Task draft berhasil dibuat.');
    } catch (caught) {
      setError(caught);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Panel title="Buat task draft" titleId="buat-task" id="buat-task-panel">
      <form className="grid gap-4 md:grid-cols-2" onSubmit={submit} noValidate>
        <div>
          <label htmlFor="task-bu" className={labelClass}>
            Unit bisnis
          </label>
          <select
            id="task-bu"
            name="business_unit_id"
            className={inputClass}
            value={businessUnitId}
            onChange={(event) => setBusinessUnitId(event.target.value)}
            aria-describedby={fieldErrors.business_unit_id ? 'task-bu-error' : undefined}
          >
            {creatableUnits.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.name}
              </option>
            ))}
          </select>
          <FieldHint id="task-bu-error" error={fieldErrorText(fieldErrors.business_unit_id)} />
        </div>
        <div>
          <label htmlFor="task-priority" className={labelClass}>
            Prioritas (1 = tertinggi)
          </label>
          <select
            id="task-priority"
            name="priority"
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
          <FieldHint id="task-priority-error" error={fieldErrorText(fieldErrors.priority)} />
        </div>
        <div className="md:col-span-2">
          <label htmlFor="task-title" className={labelClass}>
            Judul
          </label>
          <input
            id="task-title"
            name="title"
            className={inputClass}
            value={title}
            maxLength={240}
            required
            onChange={(event) => setTitle(event.target.value)}
            aria-invalid={fieldErrors.title ? true : undefined}
            aria-describedby={fieldErrors.title ? 'task-title-error' : undefined}
          />
          <FieldHint id="task-title-error" error={fieldErrorText(fieldErrors.title)} />
        </div>
        <div className="md:col-span-2">
          <label htmlFor="task-description" className={labelClass}>
            Deskripsi (opsional)
          </label>
          <textarea
            id="task-description"
            name="description"
            className={`${inputClass} min-h-24`}
            value={description}
            maxLength={10000}
            onChange={(event) => setDescription(event.target.value)}
            aria-describedby={fieldErrors.description ? 'task-description-error' : undefined}
          />
          <FieldHint id="task-description-error" error={fieldErrorText(fieldErrors.description)} />
        </div>
        <div>
          <label htmlFor="task-due" className={labelClass}>
            Tenggat (opsional)
          </label>
          <input
            id="task-due"
            name="due_at"
            type="datetime-local"
            className={inputClass}
            value={dueAt}
            onChange={(event) => setDueAt(event.target.value)}
          />
          <FieldHint id="task-due-error" error={fieldErrorText(fieldErrors.due_at)} />
        </div>
        <div className="flex items-end justify-end">
          <button type="submit" className={buttonClass.primary} disabled={submitting || !title.trim()}>
            {submitting ? 'Menyimpan…' : 'Simpan draft'}
          </button>
        </div>
        <div className="md:col-span-2 space-y-2">
          {error ? <ErrorBanner message={describeApiError(error)} /> : null}
          {success ? <SuccessBanner message={success} /> : null}
        </div>
      </form>
    </Panel>
  );
}

export function TasksView() {
  const me = useMe();
  const { busWith, hasAnyBu } = useSession();
  const { selected } = useBusinessUnit();
  const readableUnits = busWith(PERMISSIONS.tasksRead);
  const [unitFilter, setUnitFilter] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<TaskStatus | ''>('');

  // The topbar selection is the default filter; the local filter can narrow it further.
  const effectiveUnit = unitFilter || (selected !== 'all' ? selected : '');
  const unitAllowed = !effectiveUnit || readableUnits.some((unit) => unit.id === effectiveUnit);
  const canRead = hasAnyBu(PERMISSIONS.tasksRead);

  const list = usePaginatedList<Task>(canRead && unitAllowed ? '/api/v1/tasks' : null, {
    business_unit_id: effectiveUnit || undefined,
    status: statusFilter || undefined,
    limit: 20,
  });

  if (!canRead) {
    return (
      <>
        <PageHeader title="Tasks" />
        <Forbidden message="Anda belum memiliki akses untuk melihat task di unit bisnis mana pun." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tasks"
        description="Task draft per unit bisnis. Pada Phase 0 task hanya dapat dibuat sebagai draft; alur kerja dan agent menyusul di Phase 1."
      />

      <CreateTaskForm
        onCreated={(task) => {
          // Only show the new draft immediately if it matches the active filters.
          if ((!effectiveUnit || task.business_unit_id === effectiveUnit) && (!statusFilter || task.status === statusFilter)) {
            list.prepend(task);
          }
        }}
      />

      <Panel
        title="Daftar task"
        titleId="task-list-heading"
        actions={
          <div className="flex flex-wrap gap-2">
            <label htmlFor="filter-bu" className="sr-only">
              Filter unit bisnis
            </label>
            <select
              id="filter-bu"
              className={`${inputClass} w-52`}
              value={unitFilter}
              onChange={(event) => setUnitFilter(event.target.value)}
            >
              <option value="">{selected !== 'all' ? 'Unit terpilih' : 'Semua unit'}</option>
              {readableUnits.map((unit) => (
                <option key={unit.id} value={unit.id}>
                  {unit.name}
                </option>
              ))}
            </select>
            <label htmlFor="filter-status" className="sr-only">
              Filter status
            </label>
            <select
              id="filter-status"
              className={`${inputClass} w-48`}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as TaskStatus | '')}
            >
              <option value="">Semua status</option>
              {TASK_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {TASK_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {!unitAllowed ? (
          <Forbidden message="Anda tidak memiliki akses untuk melihat task di unit bisnis ini." />
        ) : list.loading ? (
          <LoadingState label="Memuat task…" />
        ) : list.error ? (
          <ErrorBanner message={describeApiError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>Belum ada task.</EmptyState>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <caption className="sr-only">Daftar task</caption>
                <thead className="text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th scope="col" className="py-2 pr-4">Judul</th>
                    <th scope="col" className="py-2 pr-4">Unit</th>
                    <th scope="col" className="py-2 pr-4">Status</th>
                    <th scope="col" className="py-2 pr-4">Prioritas</th>
                    <th scope="col" className="py-2 pr-4">Dibuat oleh</th>
                    <th scope="col" className="py-2 pr-4">Dibuat</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/5" data-testid="task-rows">
                  {list.items.map((task) => (
                    <tr key={task.id} data-task-id={task.id}>
                      <td className="max-w-xs py-3 pr-4">
                        <p className="truncate font-medium text-white">{task.title}</p>
                        {task.description ? (
                          <p className="truncate text-xs text-slate-400">{task.description}</p>
                        ) : null}
                      </td>
                      <td className="py-3 pr-4 text-slate-300">{businessUnitName(me, task.business_unit_id)}</td>
                      <td className="py-3 pr-4">
                        <Chip tone={TASK_STATUS_TONES[task.status]}>{TASK_STATUS_LABELS[task.status]}</Chip>
                      </td>
                      <td className="py-3 pr-4 text-slate-300">{task.priority}</td>
                      <td className="py-3 pr-4 text-slate-300">{task.requested_by.display_name}</td>
                      <td className="py-3 pr-4 text-slate-400">{formatDateTime(task.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {list.loadMoreError ? (
              <div className="mt-3">
                <ErrorBanner message={describeApiError(list.loadMoreError)} />
              </div>
            ) : null}
            {list.nextCursor ? (
              <div className="mt-4 flex justify-center">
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
          </>
        )}
      </Panel>
    </div>
  );
}
