'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource, usePaginatedList } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import {
  CLOSED_SUBMISSION_STATUSES,
  describeStockError,
  platformLabel,
  SUBMISSION_STATUS_LABELS,
  SUBMISSION_STATUS_TONES,
} from '@/lib/stockFormat';
import type { StockItemDetail, StockPlatform, StockSubmission } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, SuccessBanner } from '../ui';
import { RequestApprovalDialog } from './RequestApprovalDialog';
import { TakedownBanner } from './TakedownBanner';

/**
 * The item's marketplace submissions, newest change first, and a request for each enabled marketplace that
 * has no open submission for this item (`canRequest`: the user may edit this active item). The API checks the
 * marketplace, the rights gate, the checklist and the open submission again.
 */
export function ItemSubmissions({ item, canRequest, onRequested }: { item: StockItemDetail; canRequest: boolean; onRequested: () => void }) {
  const query = useMemo(() => ({ business_unit_id: item.business_unit_id, item_id: item.id, limit: 50 }), [item.business_unit_id, item.id]);
  const list = usePaginatedList<StockSubmission>('/api/v1/stock/submissions', query);
  const platforms = useApiResource<{ items: StockPlatform[] }>(canRequest ? '/api/v1/stock/platforms' : null, {
    business_unit_id: item.business_unit_id,
  });
  const [requesting, setRequesting] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const open = new Set(list.items.filter((entry) => !CLOSED_SUBMISSION_STATUSES.has(entry.status)).map((entry) => entry.platform_key));
  const requestable = list.loading
    ? []
    : (platforms.data?.items ?? []).filter((platform) => platform.enabled && !open.has(platform.platform_key)).map((platform) => platform.platform_key);

  return (
    <div className="space-y-3" data-testid="item-submissions">
      {message ? <SuccessBanner message={message} /> : null}
      {list.items.map((submission) => (
        <TakedownBanner key={`takedown:${submission.id}`} submission={submission} />
      ))}
      {list.loading ? (
        <LoadingState label="Memuat pengajuan…" />
      ) : list.error ? (
        <ErrorBanner message={describeStockError(list.error)} />
      ) : list.items.length === 0 ? (
        <EmptyState>Item ini belum pernah diajukan ke marketplace.</EmptyState>
      ) : (
        <ul className="space-y-2">
          {list.items.map((submission) => (
            <li
              key={submission.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/10 px-3 py-2 text-sm"
              data-testid="item-submission"
            >
              <span className="min-w-0 text-slate-200">
                {platformLabel(submission.platform_key)} · diperbarui {formatDateTime(submission.updated_at)}
                {submission.external_asset_id ? ` · ID ${visibleText(submission.external_asset_id)}` : ''}
              </span>
              <span className="flex flex-wrap items-center gap-2">
                <Chip tone={tone(SUBMISSION_STATUS_TONES, submission.status)}>{visibleText(label(SUBMISSION_STATUS_LABELS, submission.status))}</Chip>
                <Link href={`/stock/submissions?id=${submission.id}`} className={buttonClass.ghost}>
                  Buka pengajuan
                </Link>
              </span>
            </li>
          ))}
        </ul>
      )}
      {canRequest ? (
        <div className="flex flex-wrap gap-2">
          {platforms.error ? <ErrorBanner message={describeStockError(platforms.error)} /> : null}
          {requestable.map((platformKey) => (
            <button key={platformKey} type="button" className={buttonClass.primary} onClick={() => setRequesting(platformKey)}>
              Minta persetujuan {platformLabel(platformKey)}…
            </button>
          ))}
          {!platforms.loading && !list.loading && platforms.data && requestable.length === 0 ? (
            <p className="text-sm text-slate-400">Tidak ada marketplace aktif tanpa pengajuan terbuka untuk item ini.</p>
          ) : null}
        </div>
      ) : null}
      {requesting ? (
        <RequestApprovalDialog
          item={item}
          platformKey={requesting}
          onCancel={() => setRequesting(null)}
          onRequested={() => {
            setRequesting(null);
            setMessage('Pengajuan dikirim ke penyetuju.');
            list.reload();
            onRequested();
          }}
        />
      ) : null}
    </div>
  );
}
