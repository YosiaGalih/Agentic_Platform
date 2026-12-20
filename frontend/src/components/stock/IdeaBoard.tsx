'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { api } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { usePaginatedList } from '@/lib/hooks';
import { canEditStock, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import {
  AGENT_IDEA_LABEL,
  describeStockError,
  IDEA_STATUS_LABELS,
  IDEA_STATUS_TONES,
  PLATFORM_LABELS,
  PRIORITY_LABELS,
} from '@/lib/stockFormat';
import { IDEA_STATUSES, type IdeaStatus, type StockIdea } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel, UntrustedText } from '../ui';
import { IdeaForm } from './IdeaForm';
import { StockUnitSelect, useStockUnit } from './StockUnit';

type Move = 'accept' | 'discard' | 'done';

/** The moves a person makes from each status (DESIGN section 5.1); IN_PRODUCTION follows from linking an item. */
const MOVES: Record<string, Move[]> = {
  PROPOSED: ['accept', 'discard'],
  ACCEPTED: ['discard'],
  IN_PRODUCTION: ['done', 'discard'],
};

const MOVE_LABELS: Record<Move, string> = { accept: 'Terima', discard: 'Buang', done: 'Tandai selesai' };

const EDITABLE = new Set(['PROPOSED', 'ACCEPTED']);

function IdeaCard({ idea, canEdit, onChanged }: { idea: StockIdea; canEdit: boolean; onChanged: (idea: StockIdea) => void }) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<Move | null>(null);
  const [error, setError] = useState<unknown>(undefined);

  async function move(target: Move) {
    setBusy(target);
    setError(undefined);
    try {
      onChanged(await api.post<StockIdea>(`/api/v1/stock/ideas/${idea.id}/${target}`, { expected_version: idea.version }));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <li className="space-y-3 rounded-xl border border-white/10 bg-slate-950/40 p-4" data-testid="idea-card" data-idea-id={idea.id}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium text-white" data-testid="idea-title">
            {visibleText(idea.title)}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            {idea.source === 'AGENT' ? 'Dari agent' : `Oleh ${visibleText(idea.created_by?.display_name ?? 'sistem')}`} ·{' '}
            {formatDateTime(idea.created_at)} · prioritas {label(PRIORITY_LABELS, idea.priority)}
          </p>
        </div>
        <Chip tone={tone(IDEA_STATUS_TONES, idea.status)}>
          <span data-testid="idea-status">{visibleText(label(IDEA_STATUS_LABELS, idea.status))}</span>
        </Chip>
      </div>
      {idea.source === 'AGENT' ? (
        <p className="rounded-lg border border-violet-400/30 bg-violet-500/10 px-3 py-2 text-xs text-violet-100" data-testid="agent-idea-label">
          {AGENT_IDEA_LABEL}
        </p>
      ) : null}
      {editing ? (
        <IdeaForm
          businessUnitId={idea.business_unit_id}
          idea={idea}
          onSaved={(saved) => {
            setEditing(false);
            onChanged(saved);
          }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <>
          <UntrustedText text={idea.concept} testId="idea-concept" />
          {idea.rationale ? (
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-slate-400">Alasan agent</p>
              <UntrustedText text={idea.rationale} />
            </div>
          ) : null}
          {idea.shot_notes ? (
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-slate-400">Catatan pengambilan gambar</p>
              <UntrustedText text={idea.shot_notes} />
            </div>
          ) : null}
          <div className="flex flex-wrap gap-1">
            {idea.target_platforms.map((key) => (
              <Chip key={key} tone="info">
                {visibleText(label(PLATFORM_LABELS, key))}
              </Chip>
            ))}
            {idea.keywords_seed.map((keyword) => (
              <Chip key={keyword}>{visibleText(keyword)}</Chip>
            ))}
          </div>
        </>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {idea.status === 'ACCEPTED' || idea.status === 'IN_PRODUCTION' ? (
          <Link href={`/stock/items?idea=${idea.id}`} className={buttonClass.ghost}>
            Lihat item
          </Link>
        ) : null}
        {canEdit && !editing && EDITABLE.has(idea.status) ? (
          <button type="button" className={buttonClass.ghost} onClick={() => setEditing(true)}>
            Ubah
          </button>
        ) : null}
        {canEdit && !editing
          ? (MOVES[idea.status] ?? []).map((target) => (
              <button
                key={target}
                type="button"
                className={target === 'discard' ? buttonClass.ghost : buttonClass.secondary}
                onClick={() => void move(target)}
                disabled={busy !== null}
              >
                {busy === target ? 'Menyimpan…' : MOVE_LABELS[target]}
              </button>
            ))
          : null}
      </div>
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </li>
  );
}

export function IdeaBoard() {
  const me = useMe();
  const { units, unitId, setUnitId } = useStockUnit(PERMISSIONS.stockRead);
  const [statusFilter, setStatusFilter] = useState<IdeaStatus | ''>('');
  const [changed, setChanged] = useState<Record<string, StockIdea>>({});
  const query = useMemo(
    () => ({ business_unit_id: unitId ?? undefined, status: statusFilter || undefined, limit: 50 }),
    [unitId, statusFilter],
  );
  const list = usePaginatedList<StockIdea>(unitId ? '/api/v1/stock/ideas' : null, query);

  if (!unitId) {
    return (
      <>
        <PageHeader title="Ide stock" />
        <Forbidden message="Anda belum memiliki akses Stock Video di unit bisnis mana pun." />
      </>
    );
  }
  const canEdit = canEditStock(me, unitId);
  const ideas = list.items.map((idea) => {
    const newer = changed[idea.id];
    return newer && newer.version >= idea.version ? newer : idea;
  });
  const remember = (idea: StockIdea) => setChanged((current) => ({ ...current, [idea.id]: idea }));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Ide stock"
        description="Backlog ide klip stock. Ide dari orang langsung diterima; usulan agent menunggu diterima atau dibuang. Item pertama dari ide yang diterima memindahkannya ke produksi."
        actions={<StockUnitSelect id="idea-unit" units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {canEdit ? (
        <Panel title="Ide baru" titleId="idea-create-heading">
          <IdeaForm
            businessUnitId={unitId}
            onSaved={(idea) => {
              remember(idea);
              list.prepend(idea, (loaded) => loaded.id === idea.id);
            }}
          />
        </Panel>
      ) : null}
      <Panel
        title="Backlog"
        titleId="idea-list-heading"
        actions={
          <>
            <label htmlFor="idea-filter-status" className="sr-only">
              Filter status
            </label>
            <select
              id="idea-filter-status"
              className={`${inputClass} w-44`}
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as IdeaStatus | '')}
            >
              <option value="">Semua status</option>
              {IDEA_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {IDEA_STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </>
        }
      >
        {list.loading ? (
          <LoadingState label="Memuat ide…" />
        ) : list.error ? (
          <ErrorBanner message={describeStockError(list.error)} />
        ) : ideas.length === 0 ? (
          <EmptyState>{statusFilter ? 'Tidak ada ide dengan status ini.' : 'Belum ada ide.'}</EmptyState>
        ) : (
          <>
            <ul className="space-y-3" data-testid="idea-list">
              {ideas.map((idea) => (
                <IdeaCard key={idea.id} idea={idea} canEdit={canEdit} onChanged={remember} />
              ))}
            </ul>
            {list.loadMoreError ? <ErrorBanner message={describeStockError(list.loadMoreError)} /> : null}
            {list.nextCursor ? (
              <div className="mt-4 flex justify-center">
                <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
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
