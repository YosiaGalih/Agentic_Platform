'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { openSignedUrl } from '@/lib/media';
import type { SignedUrl } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { describeAssetError } from './assetErrors';

/** Asks for a signed original (audited, limited per hour) and lets the browser save it. */
export function DownloadOriginal({ assetId, label = 'Unduh file asli', primary = false }: { assetId: string; label?: string; primary?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [refused, setRefused] = useState(false);

  async function download() {
    setBusy(true);
    setError(undefined);
    setRefused(false);
    try {
      const signed = await api.post<SignedUrl>(`/api/v1/assets/${assetId}/original-url`, { purpose: 'DOWNLOAD' });
      setRefused(!openSignedUrl(signed.url));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <button type="button" className={primary ? buttonClass.primary : buttonClass.secondary} onClick={() => void download()} disabled={busy}>
        {busy ? 'Menyiapkan unduhan…' : label}
      </button>
      <p className="text-xs text-slate-500">Setiap unduhan file asli tercatat di audit log dan dibatasi per jam.</p>
      {refused ? <ErrorBanner message="Tautan unduhan tidak valid. Muat ulang halaman lalu coba lagi." /> : null}
      {error ? <ErrorBanner message={describeAssetError(error)} /> : null}
    </div>
  );
}
