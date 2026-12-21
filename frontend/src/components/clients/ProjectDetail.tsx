'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useState, type ReactNode } from 'react';

import { label, tone } from '@/lib/assetFormat';
import {
  describeClientError,
  formatDate,
  formatRupiah,
  OVERRIDE_KIND_LABELS,
  PROJECT_LIFECYCLE_LABELS,
  PROJECT_STAGE_LABELS,
  PROJECT_STAGE_TONES,
} from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import {
  canCancelProjects,
  canDownloadPreviews,
  canEditClients,
  canEditCreativeIn,
  canGrantOverrides,
  canReadInvoices,
} from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { ClientOverride, ClientProject } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { CancelProjectDialog } from './CancelProjectDialog';
import { MilestoneList } from './MilestoneList';
import { isOverrideKind, OverrideDialog } from './OverrideDialog';
import { ProjectMoneyPanel } from './ProjectMoneyPanel';
import { RefundPanel } from './RefundPanel';
import { rememberInAddress } from './useAddressItem';
import { VideoList } from './VideoList';

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[10rem_minmax(0,1fr)]">
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="min-w-0 break-words text-sm text-slate-100">{children}</dd>
    </div>
  );
}

function OverrideRows({ project, overrides }: { project: ClientProject; overrides: ClientOverride[] }) {
  if (overrides.length === 0) {
    return <EmptyState>Belum ada override.</EmptyState>;
  }
  return (
    <ul className="divide-y divide-white/5">
      {overrides.map((override) => {
        const video = project.videos.find((candidate) => candidate.id === override.video_id);
        return (
          <li key={override.id} className="space-y-1 py-2 text-sm" data-testid="override-row">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-white">{visibleText(label(OVERRIDE_KIND_LABELS, override.kind))}</span>
              {video ? <span className="text-xs text-slate-400">{visibleText(video.code)}</span> : null}
              {override.consumed_at ? <Chip>{`Dipakai ${formatDateTime(override.consumed_at)}`}</Chip> : <Chip tone="warning">Belum dipakai</Chip>}
            </div>
            <p className="whitespace-pre-wrap break-words text-slate-200">{visibleText(override.reason)}</p>
            <p className="text-xs text-slate-400">{`${visibleText(override.granted_by.display_name)}, ${formatDateTime(override.granted_at)}`}</p>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * One client project (DESIGN section 12): the facts and money the reader may see (the API leaves out contacts
 * without clients.read and amounts without clients.invoices.read), its videos with stages, revisions, studio
 * work and previews, its milestones and the Owner's overrides. Every stage and amount comes from the API; every
 * button is a convenience the API checks again.
 */
export function ProjectDetail({ projectId }: { projectId: string }) {
  const me = useMe();
  const searchParams = useSearchParams();
  const valid = isUuid(projectId);
  const path = `/api/v1/client-projects/${projectId}`;
  // Kept while it reloads, so a refresh after a money change does not blank the page.
  const resource = useApiResource<ClientProject>(valid ? path : null, undefined, { keepPreviousData: true });
  const overrides = useApiResource<{ items: ClientOverride[] }>(valid ? `${path}/overrides` : null);
  const [saved, setSaved] = useState<ClientProject | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const requestedKind = searchParams.get('override');
  const [dialog, setDialog] = useState(() => isOverrideKind(requestedKind));
  const [cancelling, setCancelling] = useState(() => searchParams.get('cancel') === '1');
  const loaded = resource.data;
  const project = saved && loaded && saved.id === loaded.id && saved.version >= loaded.version ? saved : (loaded ?? saved);

  const apply = useCallback((result: ClientProject) => {
    setSaved(result);
    setMessage(null);
  }, []);

  // An invoice issued or voided, or a payment recorded, changes the figures and gates the API derives: read the
  // project again (its version does not move, so the copy a dialog returned must not win).
  const { reload: reloadProject } = resource;
  const moneyChanged = useCallback(() => {
    setSaved(null);
    reloadProject();
  }, [reloadProject]);

  const openCancel = useCallback((open: boolean) => {
    setCancelling(open);
    rememberInAddress('cancel', open ? '1' : null);
  }, []);

  if (!valid) {
    return <ErrorBanner message="Alamat proyek tidak valid." />;
  }
  if (resource.error && !project) {
    return <ErrorBanner message={describeClientError(resource.error)} />;
  }
  if (!project) {
    return <LoadingState label="Memuat proyek…" />;
  }

  const unitId = project.business_unit_id;
  const open = project.lifecycle === 'OPEN';
  const mayGrant = canGrantOverrides(me, unitId) && open;
  const mayCancel = canCancelProjects(me, unitId) && open;
  const readsMoney = canReadInvoices(me, unitId);
  const money = project.money;
  return (
    <div className="space-y-6">
      <PageHeader
        title={visibleText(project.title)}
        description={
          <span>
            <Link href={`/clients/${project.client.id}`} className="text-violet-300 hover:underline">
              {visibleText(project.client.display_name)}
            </Link>
            {` · ${visibleText(project.code)}`}
          </span>
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Chip tone={tone(PROJECT_STAGE_TONES, project.stage)}>{visibleText(label(PROJECT_STAGE_LABELS, project.stage))}</Chip>
            {!open ? <Chip>{visibleText(label(PROJECT_LIFECYCLE_LABELS, project.lifecycle))}</Chip> : null}
            {mayCancel ? (
              <button type="button" className={buttonClass.danger} onClick={() => openCancel(true)}>
                Batalkan proyek…
              </button>
            ) : null}
          </div>
        }
      />
      {message ? <SuccessBanner message={message} /> : null}

      <Panel title="Ringkasan">
        <dl className="space-y-3">
          <Fact term="Tenggat kirim">
            <span className="flex flex-wrap items-center gap-2">
              {formatDate(project.delivery_due)}
              {project.overdue ? <Chip tone="danger">Lewat tenggat</Chip> : null}
            </span>
          </Fact>
          <Fact term="DP">{money.dp_paid ? 'Terverifikasi (atau tanpa DP)' : 'Belum terverifikasi'}</Fact>
          {money.contract_total !== null ? <Fact term="Nilai kontrak">{formatRupiah(money.contract_total)}</Fact> : null}
          {money.outstanding !== null ? <Fact term="Sisa tagihan">{formatRupiah(money.outstanding)}</Fact> : null}
          {project.client.contact_name ? <Fact term="Kontak">{visibleText(project.client.contact_name)}</Fact> : null}
          {project.client.phone ? <Fact term="Telepon">{visibleText(project.client.phone)}</Fact> : null}
          {project.client.email ? <Fact term="Email">{visibleText(project.client.email)}</Fact> : null}
          {project.completed_at ? <Fact term="Selesai">{formatDateTime(project.completed_at)}</Fact> : null}
          {project.cancelled_at ? <Fact term="Dibatalkan">{formatDateTime(project.cancelled_at)}</Fact> : null}
        </dl>
      </Panel>

      {readsMoney ? <ProjectMoneyPanel key={project.lifecycle} project={project} onChanged={moneyChanged} /> : null}
      {readsMoney && project.lifecycle === 'CANCELLED' ? <RefundPanel project={project} /> : null}

      <Panel title="Video">
        <VideoList
          project={project}
          mayStart={canEditCreativeIn(me, unitId)}
          mayDownload={canDownloadPreviews(me, unitId)}
          mayRetry={canEditCreativeIn(me, unitId)}
          onChanged={apply}
        />
      </Panel>

      <Panel title="Milestone">
        <MilestoneList project={project} mayEdit={canEditClients(me, unitId)} onChanged={apply} />
      </Panel>

      <Panel
        title="Override Owner"
        actions={
          mayGrant ? (
            <button type="button" className={buttonClass.secondary} onClick={() => setDialog(true)}>
              Beri override
            </button>
          ) : null
        }
      >
        {overrides.error ? <ErrorBanner message={describeClientError(overrides.error)} /> : null}
        {overrides.data ? <OverrideRows project={project} overrides={overrides.data.items} /> : null}
        <p className="mt-2 text-xs text-slate-400">
          Pengecualian satu kali dari Owner untuk mulai produksi sebelum DP, revisi di luar jatah, atau kirim file final sebelum lunas.
        </p>
      </Panel>

      {project.tasks.length > 0 ? (
        <Panel title="Task terkait">
          <ul className="space-y-1 text-sm">
            {project.tasks.map((task) => (
              <li key={task.id}>
                <Link href={`/tasks/${task.id}`} className="text-violet-300 hover:underline">
                  {visibleText(task.title)}
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}

      {cancelling && mayCancel ? (
        <CancelProjectDialog
          project={project}
          onCancel={() => openCancel(false)}
          onCancelled={(result) => {
            openCancel(false);
            setSaved(result);
            setMessage('Proyek dibatalkan. Invoice yang belum dibayar di-void, yang dibayar sebagian ditutup, dan link pengiriman dicabut.');
          }}
        />
      ) : null}
      {dialog && mayGrant ? (
        <OverrideDialog
          project={project}
          initialKind={isOverrideKind(requestedKind) ? requestedKind : undefined}
          onCancel={() => setDialog(false)}
          onGranted={(result) => {
            setDialog(false);
            overrides.reload();
            setMessage(`Override "${OVERRIDE_KIND_LABELS[result.kind]}" diberikan. Berlaku satu kali untuk video itu.`);
          }}
        />
      ) : null}
    </div>
  );
}
