'use client';

import { useState } from 'react';

import { apiGetDownload } from '@/lib/api';
import { describeClientError, formatRupiah } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { saveBlob } from '@/lib/media';
import type { Quote } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, Panel } from '../ui';

const STATE_LABELS = { CURRENT: 'Berlaku', SUPERSEDED: 'Diganti' } as const;

/**
 * The versions of a quote, newest first, with the PDF of each approved version. The PDF is downloaded through the
 * API (an attachment, never opened in the page) and saved without leaving the page.
 */
export function QuoteTimeline({ quote }: { quote: Quote }) {
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(undefined);

  async function download(versionNo: number) {
    setBusy(versionNo);
    setError(undefined);
    try {
      const { blob, filename } = await apiGetDownload(`/api/v1/client-quotes/${quote.id}/pdf`, { version_no: versionNo }, `penawaran-v${versionNo}.pdf`);
      saveBlob(blob, filename);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Panel title="Riwayat versi">
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      <ol className="space-y-2">
        {quote.versions.map((version) => (
          <li
            key={version.version_no}
            data-testid="quote-version"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/10 bg-slate-950/40 px-3 py-2 text-sm"
          >
            <div className="space-y-1">
              <p className="flex items-center gap-2 font-medium text-white">
                {`Versi ${version.version_no}`}
                <Chip tone={version.state === 'CURRENT' ? 'success' : 'neutral'}>{STATE_LABELS[version.state] ?? version.state}</Chip>
              </p>
              <p className="text-xs text-slate-400">
                {[
                  formatRupiah(version.total),
                  version.submitted_at ? `diajukan ${formatDateTime(version.submitted_at)}` : 'belum diajukan',
                  version.approved_at ? `disetujui ${formatDateTime(version.approved_at)}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            </div>
            {version.has_pdf ? (
              <button type="button" className={buttonClass.secondary} onClick={() => void download(version.version_no)} disabled={busy !== null}>
                {busy === version.version_no ? 'Mengunduh…' : `Unduh PDF v${version.version_no}`}
              </button>
            ) : null}
          </li>
        ))}
      </ol>
    </Panel>
  );
}
