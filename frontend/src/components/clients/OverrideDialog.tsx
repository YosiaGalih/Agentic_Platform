'use client';

import { useEffect, useId, useRef, useState } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { clientFieldErrorText, describeClientError, OVERRIDE_KIND_LABELS } from '@/lib/clientFormat';
import { visibleText } from '@/lib/safeText';
import type { ClientOverride, ClientProject, OverrideKind } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { QuoteDialog } from './QuoteDialog';

/** The API's limit for an override reason (DESIGN section 5.10). */
const REASON_MAX = 500;

const KINDS = Object.keys(OVERRIDE_KIND_LABELS) as OverrideKind[];

/** What each exception opens, once, for one video. */
const KIND_HELP: Record<OverrideKind, string> = {
  START_PRODUCTION_BEFORE_DP: 'Video ini boleh mulai diproduksi (ditautkan ke proyek studio) satu kali sebelum DP terverifikasi.',
  REVISION_BEYOND_ALLOWANCE: 'Satu putaran revisi klien di luar jatah video ini, dipakai oleh permintaan perubahan berikutnya.',
  DELIVER_BEFORE_PAYMENT: 'File final video ini boleh dikirim satu kali sebelum semua invoice lunas.',
};

export function isOverrideKind(value: string | null): value is OverrideKind {
  return value !== null && Object.hasOwn(OVERRIDE_KIND_LABELS, value);
}

/** Keeps the open dialog (and its kind) in the address, so the step-up sign-in returns to it. */
export function rememberOverrideDialog(kind: OverrideKind | null) {
  const url = new URL(window.location.href);
  url.searchParams.delete('override');
  if (kind) {
    url.searchParams.set('override', kind);
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

function newKey(): string {
  return crypto.randomUUID();
}

/**
 * The Owner's exception to a client gate for one video (DESIGN section 5.10): its kind, the video and a reason
 * are required, and the API needs an MFA step-up of at most 15 minutes. One Idempotency-Key per intent: a retry
 * after a lost answer returns the same override instead of a second one; the key changes with the request.
 */
export function OverrideDialog({
  project,
  initialKind,
  initialVideoId,
  onCancel,
  onGranted,
}: {
  project: ClientProject;
  initialKind?: OverrideKind;
  initialVideoId?: string;
  onCancel: () => void;
  onGranted: (result: ClientOverride) => void;
}) {
  const [kind, setKind] = useState<OverrideKind>(initialKind ?? 'START_PRODUCTION_BEFORE_DP');
  const [videoId, setVideoId] = useState(initialVideoId ?? project.videos[0]?.id ?? '');
  const [reason, setReason] = useState('');
  const [key, setKey] = useState(newKey);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const kindId = useId();
  const videoFieldId = useId();
  const reasonId = useId();
  const cancelButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    rememberOverrideDialog(kind);
  }, [kind]);

  function cancel() {
    rememberOverrideDialog(null);
    onCancel();
  }

  function change(update: () => void) {
    update();
    setKey(newKey());
  }

  async function grant() {
    setBusy(true);
    setError(undefined);
    try {
      const body = { kind, video_id: videoId, reason: reason.trim() };
      const result = await api.post<ClientOverride>(`/api/v1/client-projects/${project.id}/overrides`, body, { idempotencyKey: key });
      rememberOverrideDialog(null);
      onGranted(result);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const reasonError = clientFieldErrorText(fieldErrorsByName(error).reason);
  return (
    <QuoteDialog title="Beri override" testId="override-dialog" busy={busy} onCancel={cancel} cancelButton={cancelButton}>
      {() => (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void grant();
          }}
        >
          <div>
            <label htmlFor={kindId} className={labelClass}>
              Jenis override
            </label>
            <select id={kindId} className={inputClass} value={kind} disabled={busy} onChange={(event) => change(() => setKind(event.target.value as OverrideKind))}>
              {KINDS.map((value) => (
                <option key={value} value={value}>
                  {OVERRIDE_KIND_LABELS[value]}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-slate-400" data-testid="override-kind-help">
              {KIND_HELP[kind]}
            </p>
          </div>
          <div>
            <label htmlFor={videoFieldId} className={labelClass}>
              Video
            </label>
            <select id={videoFieldId} className={inputClass} value={videoId} disabled={busy} onChange={(event) => change(() => setVideoId(event.target.value))}>
              {project.videos.map((video) => (
                <option key={video.id} value={video.id}>
                  {visibleText(`${video.code} — ${video.title}`)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={reasonId} className={labelClass}>
              Alasan
            </label>
            <textarea
              id={reasonId}
              className={inputClass}
              rows={3}
              maxLength={REASON_MAX}
              value={reason}
              disabled={busy}
              aria-invalid={reasonError ? true : undefined}
              aria-describedby={`${reasonId}-hint`}
              onChange={(event) => change(() => setReason(event.target.value))}
            />
            <FieldHint id={`${reasonId}-hint`} error={reasonError} />
          </div>
          <p className="text-xs text-slate-400">
            Alasan tampil di halaman proyek klien bagi semua yang bisa membukanya; audit log mencatat override tanpa alasannya. Berlaku sekali. Perlu verifikasi MFA dalam 15 menit terakhir.
          </p>
          {error ? <ErrorBanner message={describeClientError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={cancel} disabled={busy}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || reason.trim() === '' || videoId === ''}>
              Beri override
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
