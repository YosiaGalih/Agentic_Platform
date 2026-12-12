'use client';

import Link from 'next/link';
import { useCallback, useState, type KeyboardEvent } from 'react';

import { describeApiError } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import { FINALIZED_STATUSES, PROJECT_STATUS_LABELS, PROJECT_STATUS_TONES } from '@/lib/studioFormat';
import type { CreativeProject } from '@/lib/types';

import { buttonClass, Chip, cx, ErrorBanner, LoadingState, PageHeader, UntrustedText } from '../ui';
import { AssetsTab } from './AssetsTab';
import { BriefTab } from './BriefTab';
import { RenderTab } from './RenderTab';
import { StoryboardEditor } from './StoryboardEditor';
import { VersionsTab } from './VersionsTab';

/** What the signed-in user may do in the project's unit (presentation only: the API checks again). */
export interface ProjectAbilities {
  edit: boolean;
  approve: boolean;
  readAssets: boolean;
  upload: boolean;
  /** Approved or delivered: its content does not change until the project is reopened. */
  finalized: boolean;
}

/** Props every tab gets. */
export interface ProjectTabProps {
  project: CreativeProject;
  can: ProjectAbilities;
  /** A change answered with the project (brief approval, new storyboard, render request). */
  onProjectChanged: (project: CreativeProject) => void;
  /** Fetch the project again (e.g. when a render finished in the worker). */
  reloadProject: () => void;
}

const TABS = [
  { key: 'brief', label: 'Brief' },
  { key: 'assets', label: 'Aset' },
  { key: 'storyboard', label: 'Storyboard' },
  { key: 'render', label: 'Render & QA' },
  { key: 'versions', label: 'Versi' },
] as const;
type TabKey = (typeof TABS)[number]['key'];

/** The tab a project opens on: where its work stands. */
function defaultTab(status: string): TabKey {
  switch (status) {
    case 'PLANNED':
      return 'storyboard';
    case 'EDITING':
    case 'QA':
      return 'render';
    case 'REVIEW':
    case 'APPROVED':
    case 'DELIVERED':
      return 'versions';
    default:
      return 'brief';
  }
}

/** The newer of two copies of the project: status changes move `updated_at`, edits also `version`. */
function newer(a: CreativeProject | undefined, b: CreativeProject | null): CreativeProject | undefined {
  if (!b || (a && a.id !== b.id)) {
    return a;
  }
  if (!a) {
    return b;
  }
  const at = Date.parse(a.updated_at);
  const bt = Date.parse(b.updated_at);
  if (bt !== at) {
    return bt > at ? b : a;
  }
  return b.version >= a.version ? b : a;
}

function ProjectTabs({ project, ...rest }: Omit<ProjectTabProps, 'can'> & { can: ProjectAbilities }) {
  const [tab, setTab] = useState<TabKey>(() => defaultTab(project.status));

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const index = TABS.findIndex((entry) => entry.key === tab);
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (step === 0) {
      return;
    }
    event.preventDefault();
    const next = TABS[(index + step + TABS.length) % TABS.length];
    if (next) {
      setTab(next.key);
      document.getElementById(`tab-${next.key}`)?.focus();
    }
  }

  const props: ProjectTabProps = { project, ...rest };
  return (
    <div>
      <div role="tablist" aria-label="Bagian proyek" className="flex flex-wrap gap-1 border-b border-white/10" onKeyDown={onKeyDown}>
        {TABS.map((entry) => (
          <button
            key={entry.key}
            id={`tab-${entry.key}`}
            type="button"
            role="tab"
            aria-selected={tab === entry.key}
            aria-controls={`tabpanel-${entry.key}`}
            tabIndex={tab === entry.key ? 0 : -1}
            onClick={() => setTab(entry.key)}
            className={cx(
              '-mb-px rounded-t-lg border-b-2 px-4 py-2 text-sm font-medium',
              tab === entry.key
                ? 'border-violet-400 text-white'
                : 'border-transparent text-slate-400 hover:text-slate-200',
            )}
          >
            {entry.label}
          </button>
        ))}
      </div>
      <div id={`tabpanel-${tab}`} role="tabpanel" aria-labelledby={`tab-${tab}`} className="pt-6">
        {tab === 'brief' ? <BriefTab {...props} /> : null}
        {tab === 'assets' ? <AssetsTab {...props} /> : null}
        {tab === 'storyboard' ? <StoryboardEditor {...props} /> : null}
        {tab === 'render' ? <RenderTab {...props} /> : null}
        {tab === 'versions' ? <VersionsTab {...props} /> : null}
      </div>
    </div>
  );
}

export function ProjectView({ projectId }: { projectId: string }) {
  const me = useMe();
  const { hasInBu } = useSession();
  const valid = isUuid(projectId);
  const resource = useApiResource<CreativeProject>(valid ? `/api/v1/creative-projects/${projectId}` : null, undefined, {
    keepPreviousData: true,
  });
  const [override, setOverride] = useState<CreativeProject | null>(null);
  const project = newer(resource.data?.id === projectId ? resource.data : undefined, override);
  const { reload } = resource;
  const reloadProject = useCallback(() => reload(), [reload]);

  if (!valid) {
    return (
      <>
        <PageHeader title="Proyek kreatif" />
        <ErrorBanner message="Data tidak ditemukan." />
      </>
    );
  }
  if (!project) {
    return resource.loading ? (
      <LoadingState label="Memuat proyek…" />
    ) : (
      <>
        <PageHeader title="Proyek kreatif" />
        <ErrorBanner message={describeApiError(resource.error)} />
      </>
    );
  }

  const unit = project.business_unit_id;
  const can: ProjectAbilities = {
    edit: hasInBu(PERMISSIONS.creativeEdit, unit),
    approve: hasInBu(PERMISSIONS.creativeApprove, unit),
    readAssets: hasInBu(PERMISSIONS.assetsRead, unit),
    upload: hasInBu(PERMISSIONS.assetsUpload, unit),
    finalized: FINALIZED_STATUSES.has(project.status),
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(project.title)}
        description={
          <>
            {businessUnitName(me, unit)} · dibuat oleh {visibleText(project.created_by.display_name)},{' '}
            {formatDateTime(project.created_at)}
            {project.revision_round > 0 ? ` · revisi ke-${project.revision_round}` : ''}
          </>
        }
        actions={
          <div className="flex items-center gap-2">
            <Chip tone={tone(PROJECT_STATUS_TONES, project.status)}>
              <span data-testid="project-status">{label(PROJECT_STATUS_LABELS, project.status)}</span>
            </Chip>
            <Link href="/studio" className={buttonClass.secondary}>
              Semua proyek
            </Link>
          </div>
        }
      />
      {project.description ? <UntrustedText text={project.description} testId="project-description" /> : null}
      {can.finalized ? (
        <p role="status" className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-100">
          Proyek sudah disetujui; brief, aset, storyboard dan render tidak dapat diubah sampai proyek dibuka kembali.
        </p>
      ) : null}
      <ProjectTabs key={project.id} project={project} can={can} onProjectChanged={setOverride} reloadProject={reloadProject} />
    </div>
  );
}
