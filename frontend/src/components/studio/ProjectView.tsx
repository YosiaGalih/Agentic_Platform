'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react';

import { describeApiError } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { revisionsText } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe, useSession } from '@/lib/session';
import { FINALIZED_STATUSES, PROJECT_STATUS_LABELS, PROJECT_STATUS_TONES } from '@/lib/studioFormat';
import type { CreativeProject, ReopenResult, StudioClientLink } from '@/lib/types';

import { buttonClass, Chip, cx, ErrorBanner, LoadingState, PageHeader, SuccessBanner, UntrustedText } from '../ui';
import { AssetsTab } from './AssetsTab';
import { BriefTab } from './BriefTab';
import { DeliveryTab } from './DeliveryTab';
import { RenderTab } from './RenderTab';
import { ReopenForm } from './ReopenForm';
import { StoryboardEditor } from './StoryboardEditor';
import { VersionsTab } from './VersionsTab';

/** What the signed-in user may do in the project's unit (presentation only: the API checks again). */
export interface ProjectAbilities {
  edit: boolean;
  approve: boolean;
  /** Make and revoke delivery links (`deliveries.manage`). */
  deliver: boolean;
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
  /** The project's link to a client video (Phase 4); null while unknown. */
  clientLink?: StudioClientLink | null;
}

const TABS = [
  { key: 'brief', label: 'Brief' },
  { key: 'assets', label: 'Aset' },
  { key: 'storyboard', label: 'Storyboard' },
  { key: 'render', label: 'Render & QA' },
  { key: 'versions', label: 'Versi & Review' },
  { key: 'delivery', label: 'Delivery' },
] as const;
type TabKey = (typeof TABS)[number]['key'];

function isTabKey(value: string | null): value is TabKey {
  return TABS.some((entry) => entry.key === value);
}

/** The tab a project opens on: where its work stands. */
function defaultTab(status: string): TabKey {
  switch (status) {
    case 'PLANNED':
      return 'storyboard';
    case 'EDITING':
    case 'QA':
      return 'render';
    case 'REVIEW':
      return 'versions';
    case 'APPROVED':
    case 'DELIVERED':
      return 'delivery';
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

/** Keeps the open tab in the address, so a reload or the return from an MFA step-up opens it again. */
function rememberTab(tab: TabKey) {
  const url = new URL(window.location.href);
  url.searchParams.set('tab', tab);
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

function ProjectTabs({ project, ...rest }: Omit<ProjectTabProps, 'can'> & { can: ProjectAbilities }) {
  const searchParams = useSearchParams();
  const [tab, setTabState] = useState<TabKey>(() => {
    const asked = searchParams.get('tab');
    return isTabKey(asked) ? asked : defaultTab(project.status);
  });

  function setTab(next: TabKey) {
    setTabState(next);
    rememberTab(next);
  }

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
        {tab === 'delivery' ? <DeliveryTab {...props} /> : null}
      </div>
    </div>
  );
}

/**
 * The client video a studio project is produced for (Phase 4 DESIGN §8): its code and how many of its client
 * revision rounds are used. A reader without the client summary learns only that there is one.
 */
function ClientLinkBanner({ link }: { link: StudioClientLink }) {
  const detailed = link.code !== null && link.client_project_id !== null && isUuid(link.client_project_id);
  return (
    <div className="rounded-lg border border-sky-400/30 bg-sky-500/10 px-4 py-3 text-sm text-sky-100" data-testid="client-link-banner">
      {detailed ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p>
            <span className="font-medium">{`Video klien ${visibleText(link.code ?? '')}`}</span>
            {link.revisions ? ` · ${revisionsText(link.revisions)}` : null}
          </p>
          <Link href={`/clients/projects/${link.client_project_id}`} className="text-violet-300 hover:underline">
            Buka proyek klien
          </Link>
        </div>
      ) : (
        <p>Proyek ini dikerjakan untuk video klien.</p>
      )}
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
  // Shown while the project is as the reopening left it.
  const [notice, setNotice] = useState<{ text: string; at: string } | null>(null);
  const project = newer(resource.data?.id === projectId ? resource.data : undefined, override);
  const { reload } = resource;
  const reloadProject = useCallback(() => reload(), [reload]);
  // Read once the project is known; a review decision or a reopening changes the revision count.
  const clientLink = useApiResource<StudioClientLink>(project ? `/api/v1/creative-projects/${project.id}/client-link` : null);
  const reloadLink = clientLink.reload;
  const round = project?.revision_round;
  const seenRound = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (round === undefined) {
      return;
    }
    if (seenRound.current !== undefined && seenRound.current !== round) {
      reloadLink();
    }
    seenRound.current = round;
  }, [round, reloadLink]);
  const link = clientLink.data?.linked ? clientLink.data : null;

  function onReopened(result: ReopenResult) {
    setOverride(result.project);
    setNotice({
      text: `Proyek dibuka kembali untuk revisi ke-${result.project.revision_round}. Brief, aset, storyboard dan render dapat diubah lagi.`,
      at: result.project.updated_at,
    });
  }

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
    deliver: hasInBu(PERMISSIONS.deliveriesManage, unit),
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
      {link ? <ClientLinkBanner link={link} /> : null}
      {notice && notice.at === project.updated_at ? <SuccessBanner message={notice.text} /> : null}
      {can.finalized ? (
        <div className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-4 py-3" data-testid="finalized-banner">
          <p role="status" className="text-sm text-emerald-100">
            Proyek sudah disetujui; brief, aset, storyboard dan render tidak dapat diubah sampai proyek dibuka kembali.
          </p>
          {can.approve ? (
            <div className="mt-3">
              <ReopenForm key={project.updated_at} project={project} clientLink={clientLink.data ?? null} onReopened={onReopened} />
            </div>
          ) : null}
        </div>
      ) : null}
      <ProjectTabs
        key={project.id}
        project={project}
        can={can}
        clientLink={clientLink.data ?? null}
        onProjectChanged={setOverride}
        reloadProject={reloadProject}
      />
    </div>
  );
}
