'use client';

import { useId, useState } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { clientFieldErrorText, describeClientError, formatDate } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientProject, Milestone } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

/** The API's limit for a milestone title. */
const TITLE_MAX = 120;

function AddMilestone({ project, onSaved, onCancel }: { project: ClientProject; onSaved: (result: ClientProject) => void; onCancel: () => void }) {
  const titleId = useId();
  const dueId = useId();
  const [title, setTitle] = useState('');
  const [dueOn, setDueOn] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      onSaved(await api.post<ClientProject>(`/api/v1/client-projects/${project.id}/milestones`, { title: title.trim(), due_on: dueOn }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const fields = fieldErrorsByName(error);
  return (
    <form
      className="mt-3 grid gap-3 rounded-lg border border-white/10 p-3 sm:grid-cols-[minmax(0,1fr)_12rem]"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <div>
        <label htmlFor={titleId} className={labelClass}>
          Judul milestone
        </label>
        <input id={titleId} className={inputClass} maxLength={TITLE_MAX} value={title} disabled={busy} onChange={(event) => setTitle(event.target.value)} aria-describedby={`${titleId}-hint`} />
        <FieldHint id={`${titleId}-hint`} error={clientFieldErrorText(fields.title)} />
      </div>
      <div>
        <label htmlFor={dueId} className={labelClass}>
          Tenggat
        </label>
        <input id={dueId} type="date" className={inputClass} value={dueOn} disabled={busy} onChange={(event) => setDueOn(event.target.value)} aria-describedby={`${dueId}-hint`} />
        <FieldHint id={`${dueId}-hint`} error={clientFieldErrorText(fields.due_on)} />
      </div>
      {error ? (
        <div className="sm:col-span-2">
          <ErrorBanner message={describeClientError(error)} />
        </div>
      ) : null}
      <div className="flex gap-2 sm:col-span-2">
        <button type="submit" className={buttonClass.primary} disabled={busy || title.trim() === '' || dueOn === ''}>
          Simpan milestone
        </button>
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={onCancel}>
          Batal
        </button>
      </div>
    </form>
  );
}

function MilestoneRow({
  project,
  milestone,
  mayEdit,
  onChanged,
}: {
  project: ClientProject;
  milestone: Milestone;
  mayEdit: boolean;
  onChanged: (result: ClientProject) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const done = milestone.done_at !== null;

  async function toggle() {
    setBusy(true);
    setError(undefined);
    try {
      onChanged(
        await api.patch<ClientProject>(`/api/v1/client-projects/${project.id}/milestones/${milestone.id}`, {
          done: !done,
          expected_version: milestone.version,
        }),
      );
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="py-2 text-sm" data-testid="milestone-row">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-slate-100">
          <input type="checkbox" checked={done} disabled={!mayEdit || busy} onChange={() => void toggle()} />
          <span className={done ? 'line-through text-slate-400' : undefined}>{visibleText(milestone.title)}</span>
        </label>
        <span className="flex items-center gap-2 text-xs text-slate-400">
          {formatDate(milestone.due_on)}
          {milestone.overdue ? <Chip tone="danger">Terlambat</Chip> : null}
        </span>
      </div>
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
    </li>
  );
}

/** The project's milestones (DESIGN section 5.6): `clients.edit` adds them and marks them done on an open project. */
export function MilestoneList({ project, mayEdit, onChanged }: { project: ClientProject; mayEdit: boolean; onChanged: (result: ClientProject) => void }) {
  const [adding, setAdding] = useState(false);
  const editable = mayEdit && project.lifecycle === 'OPEN';
  return (
    <div>
      {project.milestones.length === 0 ? <EmptyState>Belum ada milestone.</EmptyState> : null}
      <ul className="divide-y divide-white/5">
        {project.milestones.map((milestone) => (
          <MilestoneRow key={milestone.id} project={project} milestone={milestone} mayEdit={editable} onChanged={onChanged} />
        ))}
      </ul>
      {editable && !adding ? (
        <button type="button" className={`${buttonClass.secondary} mt-3`} onClick={() => setAdding(true)}>
          Tambah milestone
        </button>
      ) : null}
      {editable && adding ? (
        <AddMilestone
          project={project}
          onCancel={() => setAdding(false)}
          onSaved={(result) => {
            setAdding(false);
            onChanged(result);
          }}
        />
      ) : null}
    </div>
  );
}
