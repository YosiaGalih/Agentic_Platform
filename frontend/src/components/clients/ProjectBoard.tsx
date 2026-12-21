'use client';

import Link from 'next/link';
import { useId, useMemo, useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import {
  describeClientError,
  formatDate,
  formatRupiah,
  PROJECT_LIFECYCLE_LABELS,
  PROJECT_STAGE_LABELS,
  PROJECT_STAGE_ORDER,
  PROJECT_STAGE_TONES,
  VIDEO_STAGE_LABELS,
} from '@/lib/clientFormat';
import { usePaginatedList } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { ProjectCard, ProjectLifecycle } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel } from '../ui';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';

const LIFECYCLES: readonly ProjectLifecycle[] = ['OPEN', 'COMPLETED', 'CANCELLED'];

/** `"1 Produksi · 1 Review"`: how many videos the API counts at each stage. */
function videoStagesText(card: ProjectCard): string {
  const parts = Object.entries(card.video_stages)
    .filter(([, count]) => typeof count === 'number' && count > 0)
    .map(([stage, count]) => `${count} ${label(VIDEO_STAGE_LABELS, stage)}`);
  return parts.length > 0 ? visibleText(parts.join(' · ')) : `${card.videos.length} video`;
}

/** `"Revisi klien: …-V01 1/2 · …-V02 3/2"`: client rounds used against each video's allowance. */
function revisionsText(card: ProjectCard): string {
  const parts = card.videos.map((video) => `${video.code} ${video.revisions.used}/${video.revisions.allowance}`);
  return visibleText(`Revisi klien: ${parts.join(' · ')}`);
}

function Card({ card }: { card: ProjectCard }) {
  return (
    <li className="space-y-2 rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm" data-testid="project-card">
      <div>
        <Link href={`/clients/projects/${card.id}`} className="font-medium text-white hover:underline">
          {visibleText(card.title)}
        </Link>
        <p className="text-xs text-slate-400">{visibleText(card.code)}</p>
      </div>
      <p className="text-slate-300">{visibleText(card.client.display_name)}</p>
      <p className="text-xs text-slate-400">{`Kirim paling lambat ${formatDate(card.delivery_due)}`}</p>
      <p className="text-xs text-slate-400">{videoStagesText(card)}</p>
      {card.videos.length > 0 ? (
        <p className="text-xs text-slate-400" data-testid="card-revisions">
          {revisionsText(card)}
        </p>
      ) : null}
      {card.outstanding !== null ? <p className="text-xs text-slate-300">{`Sisa tagihan ${formatRupiah(card.outstanding)}`}</p> : null}
      <div className="flex flex-wrap gap-1">
        {card.overdue ? <Chip tone="danger">Lewat tenggat</Chip> : null}
        {card.milestones_overdue > 0 ? <Chip tone="warning">{`${card.milestones_overdue} milestone terlambat`}</Chip> : null}
        {card.lifecycle !== 'OPEN' ? <Chip>{visibleText(label(PROJECT_LIFECYCLE_LABELS, card.lifecycle))}</Chip> : null}
      </div>
    </li>
  );
}

/** The board's columns: the stages in their fixed order, then any stage this build does not know; empty ones left out. */
function groupByStage(items: ProjectCard[]): { stage: string; cards: ProjectCard[] }[] {
  const stages: string[] = [...PROJECT_STAGE_ORDER];
  for (const card of items) {
    if (!stages.includes(card.stage)) {
      stages.push(card.stage);
    }
  }
  return stages
    .map((stage) => ({ stage, cards: items.filter((card) => card.stage === stage) }))
    .filter((column) => column.cards.length > 0);
}

/**
 * The client project board of a CLIENT_SERVICES unit (DESIGN section 12): one column per stage, in the order a
 * project moves through them. Every stage comes from the API, derived from money and studio work; the board only
 * groups the cards by it. Amounts owed appear only when the API sends them (`clients.invoices.read`).
 */
export function ProjectBoard() {
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsSummaryRead);
  const [lifecycle, setLifecycle] = useState<ProjectLifecycle | ''>('OPEN');
  const selectId = useId();
  const lifecycleId = useId();
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, lifecycle: lifecycle || undefined, limit: 50 }), [unitId, lifecycle]);
  const list = usePaginatedList<ProjectCard>(unitId ? '/api/v1/client-projects' : null, query);

  const columns = groupByStage(list.items);

  if (!unitId) {
    return <Forbidden message="Proyek klien terbuka bagi peran yang membaca ringkasan klien di unit layanan video klien." />;
  }
  return (
    <div className="space-y-6">
      <PageHeader
        title="Proyek klien"
        description="Setiap proyek per tahap. Tahap dihitung server dari pembayaran dan status studio tiap video."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />
            <label htmlFor={lifecycleId} className="sr-only">
              Status proyek
            </label>
            <select
              id={lifecycleId}
              className={`${inputClass} w-48`}
              value={lifecycle}
              onChange={(event) => setLifecycle(event.target.value as ProjectLifecycle | '')}
            >
              {LIFECYCLES.map((value) => (
                <option key={value} value={value}>
                  {PROJECT_LIFECYCLE_LABELS[value]}
                </option>
              ))}
              <option value="">Semua proyek</option>
            </select>
          </div>
        }
      />
      {list.error ? <ErrorBanner message={describeClientError(list.error)} /> : null}
      {list.loading ? <LoadingState label="Memuat proyek…" /> : null}
      {!list.loading && !list.error && list.items.length === 0 ? <EmptyState>Belum ada proyek klien.</EmptyState> : null}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {columns.map(({ stage, cards }) => (
          <Panel key={stage} data-testid="stage-column" data-stage={stage}>
            <h2 className="mb-3 flex items-center justify-between gap-2 text-sm font-semibold text-white">
              <span>{visibleText(label(PROJECT_STAGE_LABELS, stage))}</span>
              <Chip tone={tone(PROJECT_STAGE_TONES, stage)}>{cards.length}</Chip>
            </h2>
            <ul className="space-y-2">
              {cards.map((card) => (
                <Card key={card.id} card={card} />
              ))}
            </ul>
          </Panel>
        ))}
      </div>
      {list.nextCursor ? (
        <div className="flex justify-center">
          <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
            {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
          </button>
        </div>
      ) : null}
    </div>
  );
}
