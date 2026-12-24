'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useMemo, useRef, useState, type FormEvent } from 'react';

import { api, describeApiError, fieldErrorsByName } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { useBusinessUnit } from '@/lib/businessUnit';
import { fieldErrorText } from '@/lib/fieldErrors';
import { formatDateTime } from '@/lib/format';
import { useFocusFirstInvalid, usePaginatedList } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import { describeStudioError, PROJECT_STATUS_LABELS, PROJECT_STATUS_TONES } from '@/lib/studioFormat';
import { PROJECT_STATUSES, type CreativeProject, type Me, type ProjectStatus } from '@/lib/types';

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
} from '../ui';

function CreateProjectForm() {
  const router = useRouter();
  const { busWith } = useSession();
  const editableUnits = busWith(PERMISSIONS.creativeEdit);
  const [businessUnitId, setBusinessUnitId] = useState(editableUnits[0]?.id ?? '');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const formRef = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(formRef, error);

  if (editableUnits.length === 0) {
    return null;
  }
  const fieldErrors = fieldErrorsByName(error);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(undefined);
    try {
      const body: Record<string, unknown> = { business_unit_id: businessUnitId, title };
      if (description.trim()) {
        body.description = description;
      }
      const project = await api.post<CreativeProject>('/api/v1/creative-projects', body);
      router.push(`/studio/${project.id}`);
    } catch (caught) {
      setError(caught);
      setSubmitting(false);
    }
  }

  return (
    <Panel title="Proyek baru" titleId="project-create-heading">
      <form ref={formRef} className="grid gap-4 md:grid-cols-2" onSubmit={submit} noValidate>
        <div>
          <label htmlFor="project-bu" className={labelClass}>
            Unit bisnis
          </label>
          <select
            id="project-bu"
            className={inputClass}
            value={businessUnitId}
            onChange={(event) => setBusinessUnitId(event.target.value)}
            aria-invalid={fieldErrors.business_unit_id ? true : undefined}
            aria-describedby={fieldErrors.business_unit_id ? 'project-bu-error' : undefined}
          >
            {editableUnits.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.name}
              </option>
            ))}
          </select>
          <FieldHint id="project-bu-error" error={fieldErrorText(fieldErrors.business_unit_id)} />
        </div>
        <div>
          <label htmlFor="project-title" className={labelClass}>
            Judul
          </label>
          <input
            id="project-title"
            className={inputClass}
            value={title}
            maxLength={200}
            required
            onChange={(event) => setTitle(event.target.value)}
            aria-invalid={fieldErrors.title ? true : undefined}
            aria-describedby={fieldErrors.title ? 'project-title-error' : undefined}
          />
          <FieldHint id="project-title-error" error={fieldErrorText(fieldErrors.title)} />
        </div>
        <div className="md:col-span-2">
          <label htmlFor="project-description" className={labelClass}>
            Deskripsi (opsional)
          </label>
          <textarea
            id="project-description"
            className={`${inputClass} min-h-20`}
            value={description}
            maxLength={4000}
            onChange={(event) => setDescription(event.target.value)}
            aria-invalid={fieldErrors.description ? true : undefined}
            aria-describedby={fieldErrors.description ? 'project-description-error' : undefined}
          />
          <FieldHint id="project-description-error" error={fieldErrorText(fieldErrors.description)} />
        </div>
        <div className="flex items-center justify-between gap-3 md:col-span-2">
          <p className="text-xs text-slate-400">
            Setelah dibuat: pilih aset, tulis brief, minta persetujuan, lalu susun storyboard dan render.
          </p>
          <button type="submit" className={buttonClass.primary} disabled={submitting || !title.trim()}>
            {submitting ? 'Membuat…' : 'Buat proyek'}
          </button>
        </div>
        {error ? (
          <div className="md:col-span-2">
            <ErrorBanner message={describeStudioError(error)} />
          </div>
        ) : null}
      </form>
    </Panel>
  );
}

function ProjectRow({ project, me }: { project: CreativeProject; me: Me }) {
  return (
    <li data-testid="project-row" data-project-id={project.id}>
      <Link
        href={`/studio/${project.id}`}
        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:border-violet-400/40 hover:bg-white/5"
      >
        <div className="min-w-0">
          <p className="truncate font-medium text-white" data-testid="project-title">
            {visibleText(project.title)}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            {businessUnitName(me, project.business_unit_id)} · diperbarui {formatDateTime(project.updated_at)}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          {project.revision_round > 0 ? <Chip>Revisi ke-{project.revision_round}</Chip> : null}
          <Chip tone={tone(PROJECT_STATUS_TONES, project.status)}>
            <span data-testid="project-status">{label(PROJECT_STATUS_LABELS, project.status)}</span>
          </Chip>
        </div>
      </Link>
    </li>
  );
}

export function ProjectList() {
  const me = useMe();
  const { busWith, hasAnyBu } = useSession();
  const { selected } = useBusinessUnit();
  const readableUnits = busWith(PERMISSIONS.creativeRead);
  const [unitFilter, setUnitFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState<ProjectStatus | ''>('');

  // The topbar selection is the default filter; the local filter can narrow it further.
  const effectiveUnit = unitFilter || (selected !== 'all' ? selected : '');
  const unitAllowed = !effectiveUnit || readableUnits.some((unit) => unit.id === effectiveUnit);
  const canRead = hasAnyBu(PERMISSIONS.creativeRead);
  const filters = useMemo(
    () => ({ business_unit_id: effectiveUnit || undefined, status: statusFilter || undefined, limit: 20 }),
    [effectiveUnit, statusFilter],
  );
  const list = usePaginatedList<CreativeProject>(
    canRead && unitAllowed ? '/api/v1/creative-projects' : null,
    filters,
  );

  if (!canRead) {
    return (
      <>
        <PageHeader title="Creative Studio" />
        <Forbidden message="Anda belum memiliki akses Creative Studio di unit bisnis mana pun." />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Creative Studio"
        description="Dari brief ke video: pilih aset yang haknya jelas, tulis dan setujui brief, susun storyboard, lalu render. Setiap render diperiksa QA sebelum menjadi versi untuk direview."
      />

      <CreateProjectForm />

      <Panel
        title="Proyek kreatif"
        titleId="project-list-heading"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="project-filter-bu" className="sr-only">
              Filter unit bisnis
            </label>
            <select
              id="project-filter-bu"
              className={`${inputClass} w-48`}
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
            <label htmlFor="project-filter-status" className="sr-only">
              Filter status
            </label>
            <select
              id="project-filter-status"
              className={`${inputClass} w-44`}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as ProjectStatus | '')}
            >
              <option value="">Semua status</option>
              {PROJECT_STATUSES.filter((status) => status !== 'GENERATING').map((status) => (
                <option key={status} value={status}>
                  {PROJECT_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {!unitAllowed ? (
          <Forbidden message="Anda tidak memiliki akses Creative Studio di unit bisnis ini." />
        ) : list.loading ? (
          <LoadingState label="Memuat proyek…" />
        ) : list.error ? (
          <ErrorBanner message={describeApiError(list.error)} />
        ) : list.items.length === 0 ? (
          <EmptyState>{statusFilter ? 'Tidak ada proyek dengan status ini.' : 'Belum ada proyek kreatif.'}</EmptyState>
        ) : (
          <>
            <ul className="space-y-2" data-testid="project-list">
              {list.items.map((project) => (
                <ProjectRow key={project.id} project={project} me={me} />
              ))}
            </ul>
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
