'use client';

import { useEffect, useState } from 'react';

import { api } from '@/lib/api';
import type { StockVideoEstimate } from '@/lib/types';
import { estimateText } from '@/lib/videoFormat';

/** What the next video or revision will probably cost, asked again whenever the choice changes. */
export function VideoEstimate({
  businessUnitId,
  seconds,
  baseVersionId,
}: {
  businessUnitId: string;
  seconds: number | null;
  baseVersionId: string | null;
}) {
  const key = `${businessUnitId}/${seconds}/${baseVersionId}`;
  const [answer, setAnswer] = useState<{ key: string; estimate?: StockVideoEstimate } | null>(null);

  useEffect(() => {
    let current = true;
    api
      .post<StockVideoEstimate>('/api/v1/stock/videos/estimate', {
        business_unit_id: businessUnitId,
        seconds,
        base_version_id: baseVersionId,
      })
      .then((estimate) => current && setAnswer({ key, estimate }))
      .catch(() => current && setAnswer({ key }));
    return () => {
      current = false;
    };
  }, [key, businessUnitId, seconds, baseVersionId]);

  const shown = answer?.key === key ? answer : null;
  return (
    <p className="text-xs text-slate-400" data-testid="video-estimate" aria-live="polite">
      {shown === null ? 'Menghitung perkiraan biaya…' : shown.estimate ? estimateText(shown.estimate) : 'Perkiraan biaya tidak tersedia.'}
    </p>
  );
}
