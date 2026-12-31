'use client';

import { useState } from 'react';

import { api } from '@/lib/api';
import { usePolledResource } from '@/lib/hooks';
import { describePublicationError, socialPlatformLabel } from '@/lib/publicationFormat';
import { visibleText } from '@/lib/safeText';
import type { SocialPlatform, VideoCaption } from '@/lib/types';

import { buttonClass, ErrorBanner, UntrustedText } from '../ui';

const POLL_MS = 2000;
const isWriting = (draft: VideoCaption | null) => draft?.status === 'PENDING' || draft?.status === 'RUNNING';

/**
 * A text for this video, drafted by the AI from its script. It costs a little AI money, so it is only written when
 * somebody asks, and only a person's click puts it into the form.
 */
export function CaptionDraft({
  versionId,
  platform,
  replaces,
  onUse,
}: {
  versionId: string;
  platform: SocialPlatform;
  /** Somebody already wrote something, which the draft would take the place of. */
  replaces: boolean;
  onUse: (caption: string, hashtags: string[]) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const latest = usePolledResource<VideoCaption | null>(`/api/v1/stock/video-versions/${versionId}/caption`, undefined, POLL_MS, {
    keepPollingWhile: isWriting,
  });
  const draft = latest.data ?? null;
  const writing = isWriting(draft);

  async function ask() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<VideoCaption>(`/api/v1/stock/video-versions/${versionId}/caption`, { platform });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
      latest.reload();
    }
  }

  return (
    <div className="space-y-2 rounded-lg border border-white/10 bg-slate-950/40 p-3" data-testid="caption-draft">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={buttonClass.secondary} onClick={() => void ask()} disabled={busy || writing}>
          {writing ? 'AI sedang menulis…' : `Minta AI menulis draf untuk ${socialPlatformLabel(platform)}`}
        </button>
        <p className="text-xs text-slate-400">Dari naskah video ini; biayanya masuk ke video ini.</p>
      </div>
      {error || latest.error ? <ErrorBanner message={describePublicationError(error ?? latest.error)} /> : null}
      {draft?.status === 'FAILED' ? (
        <p role="alert" className="text-sm text-amber-200">
          Drafnya gagal ditulis. {visibleText(draft.error ?? draft.error_code ?? '')}
        </p>
      ) : null}
      {draft?.status === 'DONE' && draft.caption !== null ? (
        <div role="status" className="space-y-2">
          <p className="text-xs text-slate-400">Draf AI untuk {socialPlatformLabel(draft.platform)}. Baca dulu sebelum dipakai.</p>
          <UntrustedText text={draft.caption} testId="caption-draft-text" />
          {draft.hashtags.length > 0 ? (
            <p className="break-words text-sm text-slate-300">{draft.hashtags.map((tag) => `#${visibleText(tag)}`).join(' ')}</p>
          ) : null}
          <button type="button" className={buttonClass.secondary} onClick={() => onUse(draft.caption ?? '', draft.hashtags)}>
            {replaces ? 'Ganti teks saya dengan draf ini' : 'Pakai draf ini'}
          </button>
        </div>
      ) : null}
    </div>
  );
}
