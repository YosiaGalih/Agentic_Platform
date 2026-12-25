'use client';

import { label } from '@/lib/assetFormat';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import { platformLabel, SUBMISSION_STATUS_LABELS, TIMELINE_LABELS } from '@/lib/stockFormat';
import type { StockTimelineEntry } from '@/lib/types';

import { EmptyState } from '../ui';

function detail(entry: StockTimelineEntry): string | null {
  if (entry.event === 'METADATA_VERSION_CREATED' && typeof entry.params.version_number === 'number') {
    return `v${entry.params.version_number}${entry.params.agent === true ? ' (draf agent)' : ''}`;
  }
  if (entry.event === 'SUBMISSION_STATUS' && typeof entry.params.platform_key === 'string' && typeof entry.params.status === 'string') {
    return `${platformLabel(entry.params.platform_key)}: ${visibleText(label(SUBMISSION_STATUS_LABELS, entry.params.status))}`;
  }
  if (
    (entry.event === 'ROYALTY_POSTED' || entry.event === 'ROYALTY_VOIDED') &&
    typeof entry.params.platform_key === 'string' &&
    typeof entry.params.lines === 'number'
  ) {
    return `${platformLabel(entry.params.platform_key)}: ${entry.params.lines} baris`;
  }
  return null;
}

/** The item's lifecycle, oldest first: idea, item, metadata versions, facts, submissions, royalties, archiving. */
export function Timeline({ entries }: { entries: StockTimelineEntry[] }) {
  if (entries.length === 0) {
    return <EmptyState>Belum ada catatan.</EmptyState>;
  }
  return (
    <ol className="space-y-2 border-l border-white/10 pl-4" data-testid="timeline">
      {entries.map((entry, index) => {
        const extra = detail(entry);
        return (
          <li key={`${entry.event}:${entry.at}:${index}`} className="text-sm" data-testid="timeline-entry" data-event={entry.event}>
            <p className="text-slate-100">
              {visibleText(label(TIMELINE_LABELS, entry.event))}
              {extra ? ` ${extra}` : ''}
            </p>
            <p className="text-xs text-slate-400">
              {entry.by ? visibleText(entry.by.display_name) : entry.event === 'METADATA_VERSION_CREATED' ? 'agent' : 'sistem'} ·{' '}
              {formatDateTime(entry.at)}
            </p>
          </li>
        );
      })}
    </ol>
  );
}
