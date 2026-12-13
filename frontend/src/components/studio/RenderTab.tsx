'use client';

import { useEffect, useRef, useState } from 'react';

import { api } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList, usePolledResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import {
  ACTIVE_RENDER_STATUSES,
  describeStudioError,
  profileLabel,
  RENDER_STATUS_LABELS,
  RENDER_STATUS_TONES,
  RENDERABLE_STATUSES,
  renderFailureMessage,
} from '@/lib/studioFormat';
import type { Page, RenderJob, RenderRequested, Storyboard } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, Panel, SuccessBanner } from '../ui';
import type { ProjectTabProps } from './ProjectView';
import { QaReportView } from './QaReport';

/** How often a render the media worker is still working on is refreshed. */
const POLL_MS = 3000;

const PROGRESS: Record<string, string> = {
  QUEUED: 'Menunggu giliran di media worker…',
  RENDERING: 'Video sedang dirender di sandbox…',
  QA: 'Hasil render sedang dipindai dan diperiksa QA…',
};

function RenderCard({ render }: { render: RenderJob }) {
  const active = ACTIVE_RENDER_STATUSES.has(render.status);
  return (
    <article className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4" data-testid="render-card" data-render-id={render.id}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-white">
          Storyboard v{render.storyboard_version} · {profileLabel(render.profile)}
        </h3>
        <Chip tone={tone(RENDER_STATUS_TONES, render.status)}>
          <span data-testid="render-status">{label(RENDER_STATUS_LABELS, render.status)}</span>
        </Chip>
      </div>
      <p className="text-xs text-slate-400">
        Diminta {visibleText(render.requested_by.display_name)}, {formatDateTime(render.created_at)}
        {render.finished_at ? ` · selesai ${formatDateTime(render.finished_at)}` : ''}
      </p>
      {active ? (
        <p role="status" className="text-sm text-sky-200">
          {PROGRESS[render.status] ?? 'Sedang diproses…'}
        </p>
      ) : null}
      {render.status === 'SUCCEEDED' && render.output_version_number ? (
        <p className="text-sm text-emerald-200" data-testid="render-output">
          Versi v{render.output_version_number} dibuat. Putar dan review di tab Versi &amp; Review.
        </p>
      ) : null}
      {render.status === 'FAILED' || render.status === 'QA_FAILED' ? (
        <p className="text-sm text-rose-200" data-testid="render-failure">
          {renderFailureMessage(render.failure_code)}
        </p>
      ) : null}
      {render.qa_report ? <QaReportView report={render.qa_report} /> : null}
    </article>
  );
}

export function RenderTab({ project, can, onProjectChanged, reloadProject }: ProjectTabProps) {
  const renders = usePaginatedList<RenderJob>(`/api/v1/creative-projects/${project.id}/renders`, { limit: 10 });
  const storyboards = useApiResource<Page<Storyboard>>(`/api/v1/creative-projects/${project.id}/storyboards`, { limit: 1 });
  const { prepend, reload: reloadRenders } = renders;
  const [requesting, setRequesting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  // One key per intended render: a retry after a lost answer gets the same render back, not a second one.
  const pending = useRef<{ storyboardId: string; key: string } | null>(null);

  const running = renders.items.find((item) => ACTIVE_RENDER_STATUSES.has(item.status));
  const polled = usePolledResource<RenderJob>(
    running ? `/api/v1/creative-projects/${project.id}/renders/${running.id}` : null,
    undefined,
    POLL_MS,
    { keepPollingWhile: (render) => ACTIVE_RENDER_STATUSES.has(render.status) },
  );
  const fresh = polled.data;
  const items = renders.items.map((item) => (fresh && item.id === fresh.id ? fresh : item));
  const active = items.some((item) => ACTIVE_RENDER_STATUSES.has(item.status));
  const finishedId = fresh && !ACTIVE_RENDER_STATUSES.has(fresh.status) ? fresh.id : null;

  // A finished render moved the project (to REVIEW, or back to EDITING): show its new status, and the
  // list as the API has it now.
  useEffect(() => {
    if (finishedId) {
      reloadRenders();
      reloadProject();
    }
  }, [finishedId, reloadRenders, reloadProject]);

  const storyboard = storyboards.data?.items[0];
  // Stored under earlier rules and no longer readable: the API would refuse it (STORYBOARD_UNREADABLE).
  const unreadable = storyboard !== undefined && storyboard.spec === null;
  const allowed = can.edit && can.readAssets && !can.finalized && RENDERABLE_STATUSES.has(project.status);

  async function request() {
    if (!storyboard) {
      return;
    }
    if (pending.current?.storyboardId !== storyboard.id) {
      pending.current = { storyboardId: storyboard.id, key: crypto.randomUUID() };
    }
    setRequesting(true);
    setError(undefined);
    setNotice(null);
    try {
      const result = await api.post<RenderRequested>(
        `/api/v1/creative-projects/${project.id}/renders`,
        { storyboard_id: storyboard.id },
        { idempotencyKey: pending.current.key },
      );
      pending.current = null;
      prepend(result.render, (loaded) => loaded.id === result.render.id);
      onProjectChanged(result.project);
      setNotice(`Render storyboard v${result.render.storyboard_version} dimulai. Halaman ini diperbarui otomatis.`);
    } catch (caught) {
      setError(caught);
    } finally {
      setRequesting(false);
    }
  }

  return (
    <div className="space-y-6">
      <Panel title="Render" titleId="render-heading">
        {storyboards.loading ? (
          <LoadingState label="Memuat storyboard…" />
        ) : !storyboard ? (
          <EmptyState>Belum ada storyboard untuk dirender. Susun storyboard lebih dulu.</EmptyState>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-slate-300">
              Storyboard terbaru: v{storyboard.version_number} · {profileLabel(storyboard.profile)} ·{' '}
              {storyboard.total_duration_seconds.toLocaleString('id-ID', { maximumFractionDigits: 2 })} detik
            </p>
            {allowed && !unreadable ? (
              <button
                type="button"
                className={buttonClass.primary}
                onClick={() => void request()}
                disabled={requesting || active}
              >
                {requesting ? 'Meminta render…' : `Render storyboard v${storyboard.version_number}`}
              </button>
            ) : null}
          </div>
        )}
        {storyboard && unreadable ? (
          <p className="mt-3 text-sm text-amber-200" data-testid="render-unreadable">
            Storyboard v{storyboard.version_number} tidak dapat dirender: isinya tidak lagi memenuhi aturan storyboard saat
            ini. Simpan versi baru di tab Storyboard.
          </p>
        ) : null}
        {allowed && active ? (
          <p className="mt-3 text-xs text-slate-400">Satu proyek merender satu video dalam satu waktu.</p>
        ) : null}
        <div className="mt-3 space-y-2" aria-live="polite">
          {error ? <ErrorBanner message={describeStudioError(error)} /> : null}
          {notice ? <SuccessBanner message={notice} /> : null}
        </div>
      </Panel>

      <Panel title="Riwayat render" titleId="render-history-heading">
        {renders.loading ? (
          <LoadingState label="Memuat render…" />
        ) : renders.error ? (
          <ErrorBanner message={describeStudioError(renders.error)} />
        ) : items.length === 0 ? (
          <EmptyState>Belum ada render.</EmptyState>
        ) : (
          <div className="space-y-3" data-testid="render-list">
            {items.map((render) => (
              <RenderCard key={render.id} render={render} />
            ))}
          </div>
        )}
        {polled.error && running ? (
          <p className="mt-2 text-xs text-amber-300">Gagal memperbarui status render; mencoba lagi.</p>
        ) : null}
        {renders.nextCursor ? (
          <div className="mt-4 flex justify-center">
            <button type="button" className={buttonClass.secondary} onClick={() => void renders.loadMore()} disabled={renders.loadingMore}>
              {renders.loadingMore ? 'Memuat…' : 'Muat lagi'}
            </button>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
