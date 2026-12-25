'use client';

import { useId, useRef, useState, type KeyboardEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { label, tone } from '@/lib/assetFormat';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusTrap } from '@/lib/focus';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import {
  attestationText,
  CHECK_RESULT_LABELS,
  CHECK_RESULT_TONES,
  checkMessage,
  describeStockError,
  platformLabel,
  RIGHTS_BLOCK_LABELS,
  stockFieldErrorText,
} from '@/lib/stockFormat';
import type { StockSubmissionDetail } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';

/** The API's limit for a decline reason. */
const DECLINE_REASON_MAX = 500;

function Row({ term, children, testId }: { term: string; children: React.ReactNode; testId?: string }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[9rem_minmax(0,1fr)]">
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{term}</dt>
      <dd className="min-w-0 break-words text-sm text-slate-100" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

/**
 * The approver's view of one submission waiting for approval (DESIGN section 5.6): the package file name, the
 * metadata version, the attestations and the checklist exactly as the requester sent them. Approving sends the
 * `payload_hash` of what is shown; the API recomputes it from the stored data and refuses a mismatch
 * (`PAYLOAD_CHANGED`), checks the rights gate and the checklist again, refuses self-approval, and needs an MFA
 * step-up of at most 15 minutes: on `STEP_UP_REQUIRED` the API client sends the approver to sign in again and
 * back to this page, whose address names the open dialog. Declining needs a reason.
 *
 * The dialog also opens by itself from the address, so the first focus is on "Batal", never on the approval.
 * `ownRequest` (the user asked for it and is not the Owner) leaves only the decline: the API refuses
 * self-approval.
 */
export function ApproveSubmissionDialog({
  submission,
  ownRequest = false,
  onCancel,
  onDecided,
}: {
  submission: StockSubmissionDetail;
  ownRequest?: boolean;
  onCancel: () => void;
  onDecided: (result: StockSubmissionDetail, message: string) => void;
}) {
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const titleId = useId();
  const reasonId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  useFocusTrap(panel, cancelButton);
  const meta = submission.metadata;
  const items = submission.checklist.items;
  const attested = Object.entries(submission.attestations);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  async function decide(action: 'approve' | 'decline') {
    setBusy(true);
    setError(undefined);
    try {
      const body = action === 'approve' ? { payload_hash: submission.payload_hash } : { reason: reason.trim() };
      const result = await api.post<StockSubmissionDetail>(`/api/v1/stock/submissions/${submission.id}/${action}`, body);
      onDecided(result, action === 'approve' ? 'Pengajuan disetujui. File dan CSV siap diunduh.' : 'Pengajuan ditolak.');
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const reasonError = stockFieldErrorText(fieldErrorsByName(error).reason, fieldErrorText);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4" onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-2xl space-y-4 overflow-y-auto rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
        data-testid="approve-dialog"
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          Setujui pengajuan ke {platformLabel(submission.platform_key)}?
        </h2>
        <dl className="space-y-2">
          <Row term="File paket" testId="approve-filename">
            <code>{visibleText(submission.package_filename)}</code>
          </Row>
          <Row term="Item">{visibleText(submission.item_title)}</Row>
          <Row term="Diminta">
            {visibleText(submission.requested_by.display_name)}, {formatDateTime(submission.requested_at)}
          </Row>
          <Row term={`Metadata v${meta.version_number}`} testId="approve-title">
            {visibleText(meta.title)}
          </Row>
          <Row term="Deskripsi" testId="approve-description">
            {visibleText(meta.description)}
          </Row>
          <Row term={`Kata kunci (${meta.keywords.length})`} testId="approve-keywords">
            <span className="flex flex-wrap gap-1">
              {meta.keywords.map((keyword, index) => (
                <span key={`${keyword}:${index}`} className="rounded bg-white/10 px-1.5 py-0.5 text-xs">
                  {visibleText(keyword)}
                </span>
              ))}
            </span>
          </Row>
          <Row term="Kategori" testId="approve-categories">
            {meta.categories.length > 0 ? meta.categories.map((entry) => visibleText(entry)).join(', ') : 'Dipilih di portal marketplace'}
          </Row>
          <Row term="Rilis (kolom Releases CSV)" testId="approve-releases">
            {submission.release_names.length > 0 ? (
              <ul className="space-y-1">
                {submission.release_names.map((name, index) => (
                  <li key={`${name}:${index}`}>{visibleText(name)}</li>
                ))}
              </ul>
            ) : (
              'Tanpa rilis'
            )}
          </Row>
          <Row term="Atestasi" testId="approve-attestations">
            {attested.length === 0 ? (
              'Tidak ada'
            ) : (
              <ul className="space-y-1">
                {attested.map(([code, value]) => (
                  <li key={code}>
                    {value ? '✓' : '✗'} {attestationText(code, items)}
                  </li>
                ))}
              </ul>
            )}
          </Row>
        </dl>
        <section aria-label="Checklist saat diajukan" className="space-y-2">
          <p className="text-xs text-slate-400">
            Checklist saat diajukan · aturan {visibleText(submission.rule_set_version)}
          </p>
          <ul className="divide-y divide-white/5 rounded-lg border border-white/10">
            {items.map((item, index) => (
              <li
                key={`${item.code}:${index}`}
                className="flex flex-wrap items-start justify-between gap-2 px-3 py-2 text-sm"
                data-testid="approve-check"
                data-code={item.code}
              >
                <span className="min-w-0 text-slate-100">{checkMessage(item)}</span>
                <Chip tone={tone(CHECK_RESULT_TONES, item.result)}>{visibleText(label(CHECK_RESULT_LABELS, item.result))}</Chip>
              </li>
            ))}
          </ul>
        </section>
        {submission.rights_blocks.length > 0 ? (
          <div role="alert" className="rounded-lg border border-rose-400/40 bg-rose-500/10 px-3 py-2 text-sm text-rose-100">
            <p className="font-medium">Gerbang hak pakai menolak klip ini sekarang; persetujuan akan ditolak.</p>
            <ul className="mt-1 list-disc pl-5">
              {submission.rights_blocks.map((block) => (
                <li key={block}>{visibleText(label(RIGHTS_BLOCK_LABELS, block))}</li>
              ))}
            </ul>
          </div>
        ) : null}
        <p className="text-xs text-slate-400">
          Persetujuan memerlukan verifikasi MFA terbaru (paling lama 15 menit). Bila MFA Anda sudah lebih lama, Anda akan diminta masuk ulang lalu
          kembali ke dialog ini; setujui lagi setelahnya. Kode persetujuan: <code>{submission.payload_hash.slice(0, 12)}</code>
        </p>
        {ownRequest ? (
          <p className="text-sm text-amber-100">Ini pengajuan Anda sendiri: penyetuju lain yang menyetujuinya. Anda tetap dapat menolaknya.</p>
        ) : null}
        {declining ? (
          <div>
            <label htmlFor={reasonId} className={labelClass}>
              Alasan penolakan
            </label>
            <textarea
              id={reasonId}
              className={inputClass}
              rows={3}
              maxLength={DECLINE_REASON_MAX}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              aria-invalid={reasonError ? true : undefined}
              aria-describedby={reasonError ? `${reasonId}-error` : undefined}
            />
            <FieldHint id={`${reasonId}-error`} error={reasonError} />
          </div>
        ) : null}
        {error && !reasonError ? <ErrorBanner message={describeStockError(error)} /> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
            Batal
          </button>
          {declining ? (
            <button
              type="button"
              className={buttonClass.danger}
              onClick={() => void decide('decline')}
              disabled={busy || reason.trim().length === 0}
            >
              {busy ? 'Mengirim…' : 'Kirim penolakan'}
            </button>
          ) : (
            <>
              <button type="button" className={buttonClass.danger} onClick={() => setDeclining(true)} disabled={busy}>
                Tolak pengajuan…
              </button>
              {ownRequest ? null : (
                <button type="button" className={buttonClass.primary} onClick={() => void decide('approve')} disabled={busy}>
                  {busy ? 'Mengirim…' : 'Setujui pengajuan'}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
