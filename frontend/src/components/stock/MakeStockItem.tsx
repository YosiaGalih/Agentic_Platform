'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { canEditStock } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { describeStockError, IDEA_STATUS_LABELS } from '@/lib/stockFormat';
import { label } from '@/lib/assetFormat';
import type { Page, StockIdea, StockItemDetail } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';

/** Ideas an item may be linked to (DESIGN section 5.1): accepted, or already in production. */
const OPEN_IDEA_STATUSES = new Set(['ACCEPTED', 'IN_PRODUCTION']);

/**
 * "Jadikan item stock": offers one clean video version of a STOCK_VIDEO unit (an upload's current version or
 * an approved render) to the stock catalogue, optionally linked to an open idea. Shown only to holders of
 * `stock.edit` in that unit; the API refuses everything else again (ITEM_EXISTS, RENDER_NOT_APPROVED, ...).
 */
export function MakeStockItem({ assetVersionId, businessUnitId }: { assetVersionId: string; businessUnitId: string }) {
  const me = useMe();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [ideaId, setIdeaId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const allowed = canEditStock(me, businessUnitId);
  const ideas = useApiResource<Page<StockIdea>>(open && allowed ? '/api/v1/stock/ideas' : null, {
    business_unit_id: businessUnitId,
    limit: 100,
  });

  if (!allowed) {
    return null;
  }
  const openIdeas = (ideas.data?.items ?? []).filter((idea) => OPEN_IDEA_STATUSES.has(idea.status));

  async function create() {
    setSubmitting(true);
    setError(undefined);
    try {
      const body: Record<string, unknown> = { asset_version_id: assetVersionId };
      if (ideaId) {
        body.idea_id = ideaId;
      }
      const item = await api.post<StockItemDetail>('/api/v1/stock/items', body);
      router.push(`/stock/items/${item.id}`);
    } catch (caught) {
      setError(caught);
      setSubmitting(false);
    }
  }

  if (!open) {
    return (
      <button type="button" className={buttonClass.secondary} onClick={() => setOpen(true)}>
        Jadikan item stock
      </button>
    );
  }
  return (
    <div className="space-y-3 rounded-lg border border-white/10 bg-slate-950/40 p-3" data-testid="make-stock-item">
      <div>
        <label htmlFor={`stock-idea-${assetVersionId}`} className={labelClass}>
          Ide stock (opsional)
        </label>
        <select
          id={`stock-idea-${assetVersionId}`}
          className={inputClass}
          value={ideaId}
          onChange={(event) => setIdeaId(event.target.value)}
          disabled={ideas.loading}
        >
          <option value="">{ideas.loading ? 'Memuat ide…' : 'Tanpa ide'}</option>
          {openIdeas.map((idea) => (
            <option key={idea.id} value={idea.id}>
              {visibleText(idea.title)} ({label(IDEA_STATUS_LABELS, idea.status)})
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} onClick={() => void create()} disabled={submitting}>
          {submitting ? 'Membuat…' : 'Buat item stock'}
        </button>
        <button type="button" className={buttonClass.secondary} onClick={() => setOpen(false)} disabled={submitting}>
          Batal
        </button>
      </div>
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
      {ideas.error ? <ErrorBanner message={describeStockError(ideas.error)} /> : null}
    </div>
  );
}
