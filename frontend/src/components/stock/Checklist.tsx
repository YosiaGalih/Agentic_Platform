'use client';

import { useState } from 'react';

import { label, tone } from '@/lib/assetFormat';
import { useApiResource } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import {
  CHECK_RESULT_LABELS,
  CHECK_RESULT_TONES,
  checkMessage,
  CHECKLIST_DISCLAIMER,
  describeStockError,
  PLATFORM_LABELS,
} from '@/lib/stockFormat';
import { STOCK_PLATFORM_KEYS, type StockChecklist, type StockPlatformKey } from '@/lib/types';

import { Chip, cx, ErrorBanner, LoadingState } from '../ui';

const KIND_LABELS: Record<string, string> = { AUTO: 'Otomatis', ATTEST: 'Atestasi', INFO: 'Info' };

/**
 * The item's checklist per marketplace under the rule set in code, with the current person-written metadata.
 * AUTO checks are computed; ATTEST checks are confirmed by a person when the submission is made (Task 6);
 * INFO never blocks. A passing checklist does not guarantee the marketplace accepts the clip.
 */
export function Checklist({ itemId }: { itemId: string }) {
  const [platform, setPlatform] = useState<StockPlatformKey>('adobe_stock');
  const checklist = useApiResource<StockChecklist>(`/api/v1/stock/items/${itemId}/checklist`, { platform });

  return (
    <div className="space-y-4" data-testid="checklist">
      <div role="tablist" aria-label="Marketplace" className="flex flex-wrap gap-2">
        {STOCK_PLATFORM_KEYS.map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={platform === key}
            onClick={() => setPlatform(key)}
            className={cx(
              'rounded-lg px-3 py-1.5 text-sm',
              platform === key ? 'bg-violet-500/25 text-white ring-1 ring-violet-400/40' : 'text-slate-300 hover:bg-white/5',
            )}
          >
            {PLATFORM_LABELS[key]}
          </button>
        ))}
      </div>
      {checklist.loading ? (
        <LoadingState label="Memeriksa checklist…" />
      ) : !checklist.data ? (
        <ErrorBanner message={describeStockError(checklist.error)} />
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Chip tone={checklist.data.passed ? 'success' : 'danger'}>
              <span data-testid="checklist-passed">
                {checklist.data.passed ? 'Semua pemeriksaan otomatis lulus' : 'Belum lulus'}
              </span>
            </Chip>
            <p className="text-xs text-slate-400">
              Aturan {visibleText(checklist.data.rule_set_version)}, diverifikasi {visibleText(checklist.data.verified_at)}
            </p>
          </div>
          {checklist.data.rules_stale ? (
            <p
              role="status"
              className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100"
              data-testid="checklist-stale"
            >
              Aturan marketplace ini terakhir diverifikasi lebih dari 180 hari lalu: periksa ulang aturan resmi marketplace
              sebelum mengajukan.
            </p>
          ) : null}
          <ul className="divide-y divide-white/5 rounded-lg border border-white/10" data-testid="checklist-items">
            {checklist.data.items.map((item, index) => (
              <li
                key={`${item.code}:${index}`}
                className="flex flex-wrap items-start justify-between gap-3 px-3 py-2 text-sm"
                data-testid="checklist-item"
                data-code={item.code}
                data-result={item.result}
              >
                <div className="min-w-0">
                  <p className="text-slate-100">{checkMessage(item)}</p>
                  <p className="text-xs text-slate-500">
                    {visibleText(item.code)} · {visibleText(label(KIND_LABELS, item.kind))}
                  </p>
                </div>
                <Chip tone={tone(CHECK_RESULT_TONES, item.result)}>{visibleText(label(CHECK_RESULT_LABELS, item.result))}</Chip>
              </li>
            ))}
          </ul>
          {checklist.data.attestations_required.length > 0 ? (
            <p className="text-xs text-amber-200">
              {checklist.data.attestations_required.length} hal harus dicentang orang saat membuat pengajuan.
            </p>
          ) : null}
          <p className="text-xs text-slate-400" data-testid="checklist-disclaimer">
            {CHECKLIST_DISCLAIMER}
          </p>
        </>
      )}
    </div>
  );
}
