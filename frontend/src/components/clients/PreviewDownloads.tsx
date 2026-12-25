'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { formatBytes, label, tone } from '@/lib/assetFormat';
import { describeClientError, PREVIEW_STATUS_LABELS, PREVIEW_STATUS_TONES, previewFailureText } from '@/lib/clientFormat';
import { formatDateTime } from '@/lib/format';
import { usePolledResource } from '@/lib/hooks';
import { openSignedUrl } from '@/lib/media';
import { visibleText } from '@/lib/safeText';
import type { ClientPreview, ProjectVideo, SignedUrl } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState } from '../ui';

/** While a preview is being made the list refreshes on its own. */
const REFRESH_MS = 5000;

/**
 * The watermarked 720p previews of one client video, newest first (DESIGN section 5.11): every summary reader
 * sees them; Sales/CS, Creative Operators and the Owner save a READY one (an attachment through a short signed
 * URL, before the client has paid); `creative.edit` asks again for a failed one. The full-resolution file stays
 * behind the final-file gate in the studio.
 */
export function PreviewDownloads({
  projectId,
  video,
  mayDownload,
  mayRetry,
}: {
  projectId: string;
  video: ProjectVideo;
  mayDownload: boolean;
  mayRetry: boolean;
}) {
  const path = `/api/v1/client-projects/${projectId}/videos/${video.id}/previews`;
  const list = usePolledResource<{ items: ClientPreview[] }>(path, undefined, REFRESH_MS, {
    keepPollingWhile: (data) => data.items.some((preview) => preview.status === 'QUEUED'),
  });
  const [requested, setRequested] = useState<ClientPreview[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const [blocked, setBlocked] = useState(false);

  const loaded = list.data?.items ?? [];
  const previews = [...requested.filter((extra) => !loaded.some((preview) => preview.id === extra.id)), ...loaded];

  async function download(preview: ClientPreview) {
    setBusy(preview.id);
    setError(undefined);
    setBlocked(false);
    try {
      const signed = await api.post<SignedUrl>(`${path}/${preview.id}/download-url`);
      setBlocked(!openSignedUrl(signed.url));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  async function retry(preview: ClientPreview) {
    setBusy(preview.id);
    setError(undefined);
    try {
      const queued = await api.post<ClientPreview>(`${path}/retry`, { asset_version_id: preview.asset_version_id });
      setRequested((current) => [queued, ...current]);
      list.reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-2" data-testid="preview-downloads">
      {list.error && !list.data ? <ErrorBanner message={describeClientError(list.error)} /> : null}
      {list.loading ? <LoadingState label="Memuat preview…" /> : null}
      {list.data && previews.length === 0 ? <EmptyState>Belum ada preview. Preview dibuat otomatis setiap kali versi baru dirender.</EmptyState> : null}
      <ul className="divide-y divide-white/5">
        {previews.map((preview) => {
          const version = `v${preview.version_number}`;
          return (
            <li key={preview.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm" data-testid="preview-row">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-white">{version}</span>
                  <Chip tone={tone(PREVIEW_STATUS_TONES, preview.status)}>{visibleText(label(PREVIEW_STATUS_LABELS, preview.status))}</Chip>
                </div>
                <p className="text-xs text-slate-400">
                  {formatDateTime(preview.created_at)}
                  {preview.size_bytes !== null ? ` · ${formatBytes(preview.size_bytes)}` : ''}
                  {preview.requested_by ? ` · diminta ${visibleText(preview.requested_by.display_name)}` : ''}
                </p>
                {preview.status === 'FAILED' ? <p className="text-xs text-rose-200">{previewFailureText(preview.error_code)}</p> : null}
              </div>
              <div className="flex gap-2">
                {preview.status === 'READY' && mayDownload ? (
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    aria-label={`Unduh preview ${version}`}
                    disabled={busy !== null}
                    onClick={() => void download(preview)}
                  >
                    {busy === preview.id ? 'Menyiapkan…' : 'Unduh preview'}
                  </button>
                ) : null}
                {preview.status === 'FAILED' && mayRetry ? (
                  <button
                    type="button"
                    className={buttonClass.secondary}
                    aria-label={`Buat ulang preview ${version}`}
                    disabled={busy !== null}
                    onClick={() => void retry(preview)}
                  >
                    Buat ulang
                  </button>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      {error ? <ErrorBanner message={describeClientError(error)} /> : null}
      {blocked ? <ErrorBanner message="Alamat unduhan tidak valid. Hubungi administrator." /> : null}
      <p className="text-xs text-slate-500">Preview 720p bertanda air untuk dikirim ke klien. Mengunduh preview tercatat di audit log.</p>
    </div>
  );
}
