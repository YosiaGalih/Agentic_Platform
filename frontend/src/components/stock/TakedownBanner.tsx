import { visibleText } from '@/lib/safeText';
import { platformLabel, takedownText } from '@/lib/stockFormat';
import type { StockSubmission } from '@/lib/types';

/**
 * Shown while a clip at the marketplace must not stay there: the API computes `needs_takedown` when it reads the
 * submission (sent, under review or accepted, and the rights gate refuses the clip now). An accepted clip is
 * taken down then marked removed; an upload still under review is cancelled where the marketplace allows it.
 */
export function TakedownBanner({
  submission,
}: {
  submission: Pick<StockSubmission, 'needs_takedown' | 'platform_key' | 'external_asset_id' | 'status'>;
}) {
  if (!submission.needs_takedown) {
    return null;
  }
  return (
    <div role="alert" className="rounded-lg border border-rose-400/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-100" data-testid="takedown-banner">
      <p className="font-medium">{takedownText(submission.status)}</p>
      <p className="mt-1 text-xs text-rose-200">
        {platformLabel(submission.platform_key)}
        {submission.external_asset_id ? ` · ID ${visibleText(submission.external_asset_id)}` : ''}
      </p>
    </div>
  );
}
