'use client';

import { useState } from 'react';

import { ASSET_KIND_LABELS, label } from '@/lib/assetFormat';
import type { Asset } from '@/lib/types';
import { isSameOrigin } from '@/lib/upload';

import { cx } from '../ui';

/**
 * The thumbnail of an asset from its signed URL (valid 5 minutes, same origin). Without one (not ready,
 * audio, an expired or failed URL) a placeholder names the kind instead.
 */
export function AssetThumbnail({ asset, className }: { asset: Asset; className?: string }) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const url = asset.thumbnail?.url ?? null;
  const usable = url !== null && url !== failedUrl && isSameOrigin(url);
  const frame = cx('aspect-video w-full overflow-hidden rounded-lg bg-slate-950/70', className);

  if (!usable) {
    return (
      <div className={cx(frame, 'flex items-center justify-center')} data-testid="asset-placeholder" aria-hidden="true">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
          {label(ASSET_KIND_LABELS, asset.kind)}
        </span>
      </div>
    );
  }
  return (
    <div className={frame}>
      {/* A signed, short-lived storage URL: Next.js must not fetch, optimize or cache it. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={url}
        alt=""
        loading="lazy"
        decoding="async"
        className="h-full w-full object-contain"
        data-testid="asset-thumbnail"
        onError={() => setFailedUrl(url)}
      />
    </div>
  );
}
