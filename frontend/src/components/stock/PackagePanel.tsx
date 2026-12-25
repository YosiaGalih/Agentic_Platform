'use client';

import { useState } from 'react';

import { api, apiDownload } from '@/lib/api';
import { openSignedUrl, saveBlob } from '@/lib/media';
import { visibleText } from '@/lib/safeText';
import { describeStockError } from '@/lib/stockFormat';
import type { StockPackageFile, StockSubmission } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';

/** The name the API gives a CSV export, used when the answer carries none (UTC date, as the server). */
function csvFallbackName(platformKey: string): string {
  const day = new Date().toISOString().slice(0, 10).replaceAll('-', '');
  return `kbt_${platformKey.replace(/[^a-z_]/g, '')}_${day}.csv`;
}

/**
 * Exports the marketplace CSV of approved submissions of one marketplace, in this order, and lets the
 * browser save it. The API checks the permission, the status, the unit and the rights gate of each one and
 * audits the export.
 */
export async function exportPackageCsv(platformKey: string, submissionIds: string[]): Promise<void> {
  const { blob, filename } = await apiDownload(
    '/api/v1/stock/submissions/package/csv',
    { platform_key: platformKey, submission_ids: submissionIds },
    csvFallbackName(platformKey),
  );
  saveBlob(blob, filename);
}

/**
 * The approved package (DESIGN section 5.7): the file under its package name, through a 5-minute signed URL
 * (audited and limited per hour), and the one-row metadata CSV. The API re-checks the rights gate on each.
 */
export function PackagePanel({ submission }: { submission: StockSubmission }) {
  const [busy, setBusy] = useState<'file' | 'csv' | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const [refused, setRefused] = useState(false);
  const fileOpen = submission.status === 'APPROVED_TO_SUBMIT' || submission.status === 'SUBMITTED';
  const csvOpen = submission.status === 'APPROVED_TO_SUBMIT';

  async function downloadFile() {
    setBusy('file');
    setError(undefined);
    setRefused(false);
    try {
      const signed = await api.post<StockPackageFile>(`/api/v1/stock/submissions/${submission.id}/package/file-url`);
      setRefused(!openSignedUrl(signed.url));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  async function downloadCsv() {
    setBusy('csv');
    setError(undefined);
    setRefused(false);
    try {
      await exportPackageCsv(submission.platform_key, [submission.id]);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  if (!fileOpen) {
    return <p className="text-sm text-slate-400">Paket tersedia setelah pengajuan disetujui dan sampai klip dikirim ke marketplace.</p>;
  }
  const filename = visibleText(submission.package_filename);
  return (
    <div className="space-y-2" data-testid="package-panel">
      <div className="flex flex-wrap gap-2">
        <button type="button" className={buttonClass.primary} onClick={() => void downloadFile()} disabled={busy !== null}>
          {busy === 'file' ? 'Menyiapkan unduhan…' : `Unduh file ${filename}`}
        </button>
        {csvOpen ? (
          <button type="button" className={buttonClass.secondary} onClick={() => void downloadCsv()} disabled={busy !== null}>
            {busy === 'csv' ? 'Menyiapkan CSV…' : 'Unduh CSV metadata'}
          </button>
        ) : null}
      </div>
      <p className="text-xs text-slate-500">Setiap unduhan paket tercatat di audit log; unduhan file dibatasi per jam.</p>
      {refused ? <ErrorBanner message="Tautan unduhan tidak valid. Muat ulang halaman lalu coba lagi." /> : null}
      {error ? <ErrorBanner message={describeStockError(error)} /> : null}
    </div>
  );
}
