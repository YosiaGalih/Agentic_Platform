import { visibleText } from '@/lib/safeText';
import { platformLabel, TAKEDOWN_TEXT } from '@/lib/stockFormat';
import type { StockSubmission } from '@/lib/types';

/**
 * Shown while an accepted clip must come down: the API computes `needs_takedown` when it reads the submission
 * (the rights gate refuses the clip now). The operator removes it at the marketplace, then marks it removed.
 */
export function TakedownBanner({ submission }: { submission: Pick<StockSubmission, 'needs_takedown' | 'platform_key' | 'external_asset_id'> }) {
  if (!submission.needs_takedown) {
    return null;
  }
  return (
    <div role="alert" className="rounded-lg border border-rose-400/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-100" data-testid="takedown-banner">
      <p className="font-medium">{TAKEDOWN_TEXT}</p>
      <p className="mt-1 text-xs text-rose-200">
        {platformLabel(submission.platform_key)}
        {submission.external_asset_id ? ` · ID ${visibleText(submission.external_asset_id)}` : ''}
      </p>
    </div>
  );
}
