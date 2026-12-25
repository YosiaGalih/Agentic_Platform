'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';

import { api } from '@/lib/api';
import { formatBytes, formatDuration, label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { openSignedUrl } from '@/lib/media';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { isStockUnit } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import {
  DECISION_LABELS,
  DECISION_TONES,
  describeStudioError,
  PROJECT_STATUS_LABELS,
  profileLabel,
} from '@/lib/studioFormat';
import type { DecisionResult, Reopening, ReviewDecision, SignedUrl, Version, VersionDetail } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { buttonClass, Chip, cx, EmptyState, ErrorBanner, LoadingState, Panel, SuccessBanner, UntrustedText } from '../ui';
import { MakeStockItem } from '../stock/MakeStockItem';
import type { ProjectAbilities, ProjectTabProps } from './ProjectView';
import { QaReportView } from './QaReport';
import { ReviewPanel } from './ReviewPanel';
import { RightsChecklist } from './RightsChecklist';
import { VideoPlayer, type PlayerHandle } from './VideoPlayer';

const VERSION_QUERY = { limit: 20 } as const;
const HISTORY_QUERY = { limit: 20 } as const;

function VersionDetailPanel({
  project,
  version,
  can,
  clientLink,
  onDecided,
}: {
  project: ProjectTabProps['project'];
  version: Version;
  can: ProjectAbilities;
  clientLink: ProjectTabProps['clientLink'];
  onDecided: (result: DecisionResult) => void;
}) {
  const me = useMe();
  const projectId = project.id;
  const detail = useApiResource<VersionDetail>(can.readAssets ? `/api/v1/creative-projects/${projectId}/versions/${version.id}` : null);
  const player = useRef<PlayerHandle | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<unknown>(undefined);
  const [blocked, setBlocked] = useState(false);
  const mediaUrl = (purpose: 'PLAY' | 'DOWNLOAD') =>
    api.post<SignedUrl>(`/api/v1/creative-projects/${projectId}/versions/${version.id}/media-url`, { purpose });
  const poster = version.thumbnail && isSameOrigin(version.thumbnail.url) ? version.thumbnail.url : undefined;

  async function download() {
    setDownloading(true);
    setDownloadError(undefined);
    setBlocked(false);
    try {
      const signed = await mediaUrl('DOWNLOAD');
      setBlocked(!openSignedUrl(signed.url));
    } catch (caught) {
      setDownloadError(caught);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <Panel
      title={`Versi v${version.version_number}`}
      titleId="version-detail-heading"
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {version.latest ? <Chip tone="info">Terbaru</Chip> : null}
          {version.approved ? <Chip tone="success">Disetujui</Chip> : null}
          <button type="button" className={buttonClass.secondary} onClick={() => void download()} disabled={downloading}>
            {downloading ? 'Menyiapkan…' : 'Unduh MP4'}
          </button>
        </div>
      }
    >
      <div className="space-y-6" data-testid="version-detail">
        <VideoPlayer
          key={version.id}
          ref={player}
          fetchUrl={() => mediaUrl('PLAY')}
          playLabel={`Putar v${version.version_number} (resolusi penuh)`}
          poster={poster}
          describeError={describeStudioError}
          testId="version-player"
        />
        <p className="text-xs text-slate-400">
          {profileLabel(version.profile)} · {version.display_width && version.display_height ? `${version.display_width} × ${version.display_height} · ` : ''}
          {formatDuration(version.duration_seconds)} · {formatBytes(version.size_bytes)} · storyboard v{version.storyboard_version} ·
          diminta {visibleText(version.requested_by.display_name)}, {formatDateTime(version.created_at)}. Memutar dan mengunduh
          file resolusi penuh tercatat di audit log.
        </p>
        {downloadError ? <ErrorBanner message={describeStudioError(downloadError)} /> : null}
        {blocked ? <ErrorBanner message="Alamat unduhan tidak valid. Hubungi administrator." /> : null}
        {version.approved && isStockUnit(me, project.business_unit_id) ? (
          // An approved render of a STOCK_VIDEO unit can become a stock item (docs/phase-3/DESIGN.md §12).
          <MakeStockItem assetVersionId={version.id} businessUnitId={project.business_unit_id} />
        ) : null}

        <section>
          <h3 className="mb-2 text-sm font-semibold text-white">Review</h3>
          <ReviewPanel
            project={project}
            version={version}
            can={can}
            player={player}
            linksToSupersede={detail.data?.active_links_to_supersede}
            clientLink={clientLink}
            onDecided={onDecided}
          />
        </section>

        {!can.readAssets ? (
          <p className="text-sm text-slate-400">Daftar input dan laporan QA membutuhkan izin membaca aset di unit bisnis ini.</p>
        ) : detail.loading ? (
          <LoadingState label="Memuat detail versi…" />
        ) : !detail.data ? (
          <ErrorBanner message={describeStudioError(detail.error)} />
        ) : (
          <>
            <section>
              <h3 className="mb-2 text-sm font-semibold text-white">Input &amp; hak pakai</h3>
              <RightsChecklist inputs={detail.data.inputs} />
            </section>
            {detail.data.qa_report ? (
              <section>
                <h3 className="mb-2 text-sm font-semibold text-white">Laporan QA</h3>
                <QaReportView report={detail.data.qa_report} />
              </section>
            ) : null}
            <section className="text-xs text-slate-500">
              <h3 className="mb-1 font-semibold text-slate-400">Alat</h3>
              <p>
                {Object.entries(detail.data.tool_versions)
                  .map(([tool, release]) => `${visibleText(tool)} ${visibleText(String(release))}`)
                  .join(' · ') || '—'}
                {detail.data.scanner_engine ? ` · ClamAV ${visibleText(detail.data.scanner_engine)}` : ''}
                {detail.data.scanner_signatures ? ` (signature ${visibleText(detail.data.scanner_signatures)})` : ''}
              </p>
            </section>
          </>
        )}
      </div>
    </Panel>
  );
}

/** The project's review history: decisions on its versions and reopenings, newest first. */
function ReviewHistory({ projectId }: { projectId: string }) {
  const decisions = usePaginatedList<ReviewDecision>(`/api/v1/creative-projects/${projectId}/decisions`, HISTORY_QUERY);
  const reopenings = usePaginatedList<Reopening>(`/api/v1/creative-projects/${projectId}/reopenings`, HISTORY_QUERY);

  return (
    <Panel title="Riwayat review" titleId="review-history-heading">
      <div className="grid gap-6 md:grid-cols-2">
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-white">Keputusan</h3>
          {decisions.loading ? (
            <LoadingState label="Memuat keputusan…" />
          ) : decisions.error ? (
            <ErrorBanner message={describeStudioError(decisions.error)} />
          ) : decisions.items.length === 0 ? (
            <p className="text-sm text-slate-400">Belum ada keputusan review.</p>
          ) : (
            <ul className="space-y-2" data-testid="decision-history">
              {decisions.items.map((decision) => (
                <li key={decision.id} className="rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm" data-testid="decision-entry">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-white">v{decision.version_number}</span>
                    <Chip tone={tone(DECISION_TONES, decision.decision)}>{label(DECISION_LABELS, decision.decision)}</Chip>
                    <span className="text-xs text-slate-400">
                      {visibleText(decision.decided_by.display_name)} · {formatDateTime(decision.created_at)}
                    </span>
                  </div>
                  <UntrustedText text={decision.note} />
                </li>
              ))}
            </ul>
          )}
          {decisions.nextCursor ? (
            <button type="button" className={buttonClass.secondary} onClick={() => void decisions.loadMore()} disabled={decisions.loadingMore}>
              {decisions.loadingMore ? 'Memuat…' : 'Muat lagi'}
            </button>
          ) : null}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-white">Dibuka kembali</h3>
          {reopenings.loading ? (
            <LoadingState label="Memuat riwayat…" />
          ) : reopenings.error ? (
            <ErrorBanner message={describeStudioError(reopenings.error)} />
          ) : reopenings.items.length === 0 ? (
            <p className="text-sm text-slate-400">Proyek belum pernah dibuka kembali.</p>
          ) : (
            <ul className="space-y-2" data-testid="reopening-history">
              {reopenings.items.map((reopening) => (
                <li key={reopening.id} className="rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm" data-testid="reopening-entry">
                  <p className="text-xs text-slate-400">
                    Dari {label(PROJECT_STATUS_LABELS, reopening.from_status)} (v{reopening.approved_version_number} disetujui) ke revisi
                    ke-{reopening.revision_round} · {visibleText(reopening.reopened_by.display_name)} · {formatDateTime(reopening.created_at)}
                  </p>
                  <UntrustedText text={reopening.reason} />
                </li>
              ))}
            </ul>
          )}
          {reopenings.nextCursor ? (
            <button type="button" className={buttonClass.secondary} onClick={() => void reopenings.loadMore()} disabled={reopenings.loadingMore}>
              {reopenings.loadingMore ? 'Memuat…' : 'Muat lagi'}
            </button>
          ) : null}
        </section>
      </div>
    </Panel>
  );
}

/** What a decision did, in a sentence. */
function decisionNotice(result: DecisionResult): string {
  const number = result.decision.version_number;
  if (result.decision.decision === 'APPROVE') {
    const revoked = result.superseded_links > 0 ? ` ${result.superseded_links} link delivery ke versi lain dicabut.` : '';
    return `Versi v${number} disetujui.${revoked} Kirim ke klien dari tab Delivery.`;
  }
  return `Perubahan diminta untuk v${number}. Proyek kembali ke penyuntingan (revisi ke-${result.project.revision_round}).`;
}

export function VersionsTab({ project, can, clientLink, onProjectChanged }: ProjectTabProps) {
  const versions = usePaginatedList<Version>(`/api/v1/creative-projects/${project.id}/versions`, VERSION_QUERY);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const noticeBanner = useRef<HTMLDivElement>(null);
  const selected = versions.items.find((item) => item.id === selectedId) ?? versions.items[0];

  // The decision's dialog and the buttons that opened it are gone: focus goes to what the decision did.
  useEffect(() => {
    if (notice) {
      noticeBanner.current?.focus();
    }
  }, [notice]);

  function onDecided(result: DecisionResult) {
    onProjectChanged(result.project);
    setNotice(decisionNotice(result));
    versions.reload();
  }

  let body: ReactNode;
  if (versions.loading) {
    body = <LoadingState label="Memuat versi…" />;
  } else if (versions.error) {
    body = <ErrorBanner message={describeStudioError(versions.error)} />;
  } else if (!selected) {
    body = <EmptyState>Belum ada versi. Setiap render yang lulus QA menjadi versi baru di sini.</EmptyState>;
  } else {
    body = (
      <>
        <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
          <Panel title="Versi" titleId="version-list-heading">
            <ul className="space-y-1" data-testid="version-list">
              {versions.items.map((version) => (
                <li key={version.id}>
                  <button
                    type="button"
                    onClick={() => setSelectedId(version.id)}
                    aria-current={version.id === selected.id ? 'true' : undefined}
                    className={cx(
                      'flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-sm',
                      version.id === selected.id ? 'bg-violet-500/20 text-white' : 'text-slate-300 hover:bg-white/5',
                    )}
                  >
                    <span>
                      v{version.version_number}
                      <span className="block text-xs text-slate-400">{formatDateTime(version.created_at)}</span>
                    </span>
                    <span className="flex flex-col items-end gap-1">
                      {version.latest ? <Chip tone="info">Terbaru</Chip> : null}
                      {version.approved ? <Chip tone="success">Disetujui</Chip> : null}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {versions.nextCursor ? (
              <div className="mt-3 flex justify-center">
                <button type="button" className={buttonClass.secondary} onClick={() => void versions.loadMore()} disabled={versions.loadingMore}>
                  {versions.loadingMore ? 'Memuat…' : 'Muat lagi'}
                </button>
              </div>
            ) : null}
          </Panel>
          <VersionDetailPanel
            key={selected.id}
            project={project}
            version={selected}
            can={can}
            clientLink={clientLink}
            onDecided={onDecided}
          />
        </div>
        <ReviewHistory key={`${project.id}:${project.updated_at}`} projectId={project.id} />
      </>
    );
  }

  // The outcome stays in one place, and so keeps focus, while the versions reload below it.
  return (
    <div className="space-y-6">
      {notice ? <SuccessBanner ref={noticeBanner} message={notice} /> : null}
      {body}
    </div>
  );
}
