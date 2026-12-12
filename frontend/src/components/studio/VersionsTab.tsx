'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import {
  ASSET_KIND_LABELS,
  ASSET_SOURCE_LABELS,
  formatBytes,
  formatDuration,
  label,
  RIGHTS_STATUS_LABELS,
  RIGHTS_STATUS_TONES,
  tone,
} from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { openSignedUrl } from '@/lib/media';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import { describeStudioError, profileLabel } from '@/lib/studioFormat';
import type { SignedUrl, Version, VersionDetail, VersionInput } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { buttonClass, Chip, cx, EmptyState, ErrorBanner, LoadingState, Panel, UntrustedText } from '../ui';
import type { ProjectTabProps } from './ProjectView';
import { QaReportView } from './QaReport';
import { VideoPlayer } from './VideoPlayer';

/** Sources whose licence terms must be checked for commercial use (DESIGN §5.5); the system never decides. */
const CHECK_LICENSE: ReadonlySet<string> = new Set(['AI_GENERATED', 'LICENSED']);

function RightsChecklist({ inputs }: { inputs: VersionInput[] }) {
  const confirmed = inputs.filter((input) => input.rights_status === 'CONFIRMED' && !input.archived).length;
  return (
    <div className="space-y-3" data-testid="rights-checklist">
      <p className={cx('text-sm font-medium', confirmed === inputs.length ? 'text-emerald-200' : 'text-amber-200')} data-testid="rights-summary">
        {confirmed} dari {inputs.length} input terkonfirmasi hak pakainya
        {confirmed === inputs.length ? '.' : ': delivery diblokir sampai semuanya dikonfirmasi.'}
      </p>
      <ul className="space-y-2">
        {inputs.map((input) => (
          <li key={input.version_id} className="rounded-lg border border-white/10 bg-slate-950/40 p-3" data-testid="version-input">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 truncate text-sm font-medium text-white">
                {visibleText(input.asset_title)} <span className="text-slate-400">(versi {input.version_number})</span>
              </p>
              <div className="flex flex-wrap gap-1">
                <Chip>{label(ASSET_KIND_LABELS, input.kind)}</Chip>
                <Chip tone={input.source === 'CLIENT_PROVIDED' ? 'violet' : 'neutral'}>{label(ASSET_SOURCE_LABELS, input.source)}</Chip>
                <Chip tone={tone(RIGHTS_STATUS_TONES, input.rights_status)}>Hak: {label(RIGHTS_STATUS_LABELS, input.rights_status)}</Chip>
                {input.archived ? <Chip tone="warning">Diarsip</Chip> : null}
              </div>
            </div>
            {input.license_note ? (
              <div className="mt-2">
                <p className="text-xs text-slate-400">Catatan lisensi saat render:</p>
                <UntrustedText text={input.license_note} />
              </div>
            ) : null}
            {CHECK_LICENSE.has(input.source) ? (
              <p className="mt-2 text-xs text-amber-300">Periksa syarat lisensi penyedia untuk penggunaan komersial.</p>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function VersionDetailPanel({ projectId, version, readAssets }: { projectId: string; version: Version; readAssets: boolean }) {
  const detail = useApiResource<VersionDetail>(readAssets ? `/api/v1/creative-projects/${projectId}/versions/${version.id}` : null);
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

        {!readAssets ? (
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

export function VersionsTab({ project, can }: ProjectTabProps) {
  const versions = usePaginatedList<Version>(`/api/v1/creative-projects/${project.id}/versions`, { limit: 20 });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = versions.items.find((item) => item.id === selectedId) ?? versions.items[0];

  if (versions.loading) {
    return <LoadingState label="Memuat versi…" />;
  }
  if (versions.error) {
    return <ErrorBanner message={describeStudioError(versions.error)} />;
  }
  if (!selected) {
    return <EmptyState>Belum ada versi. Setiap render yang lulus QA menjadi versi baru di sini.</EmptyState>;
  }

  return (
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
      <VersionDetailPanel key={selected.id} projectId={project.id} version={selected} readAssets={can.readAssets} />
    </div>
  );
}
