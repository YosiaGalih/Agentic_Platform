'use client';

import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusTrap } from '@/lib/focus';
import { formatDateTime } from '@/lib/format';
import { describeRoyaltyError, IMPORT_KIND_LABELS, overlapText } from '@/lib/royaltyFormat';
import { label } from '@/lib/assetFormat';
import { visibleText } from '@/lib/safeText';
import { platformLabel } from '@/lib/stockFormat';
import type { RoyaltyImport } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { TotalsTable } from './ImportPreview';

/** The API's limit for a rejection note. */
const NOTE_MAX = 1000;

function Row({ term, children, testId }: { term: string; children: ReactNode; testId?: string }) {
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
 * The approver's view of an import waiting for posting (DESIGN section 5.8): the file, who imported and asked,
 * the line counts and the totals per currency, gross, withholding and net apart, exactly as the posting request
 * sealed them. Approving sends that `approval_hash`; the API recomputes it (`PAYLOAD_CHANGED`), re-checks the
 * duplicates under the posting lock (`DUPLICATES_CHANGED` leaves the import waiting: the approver rejects it to
 * preview, and the importer's next posting request recounts them), refuses the importer
 * (`SELF_APPROVAL`, unless the global Owner) and needs an MFA step-up of at most 15 minutes. Opened from the
 * address after a step-up, the first focus is on "Batal". `own` leaves only the rejection.
 */
export function ApprovePostingDialog({
  record,
  own = false,
  onCancel,
  onDecided,
}: {
  record: RoyaltyImport;
  own?: boolean;
  onCancel: () => void;
  onDecided: (result: RoyaltyImport, message: string) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const titleId = useId();
  const noteId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  useFocusTrap(panel, cancelButton);
  const counts = record.line_counts;

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  async function decide(action: 'approve' | 'reject') {
    setBusy(true);
    setError(undefined);
    try {
      const body = action === 'approve' ? { approval_hash: record.approval_hash } : { note: note.trim() };
      const result = await api.post<RoyaltyImport>(`/api/v1/stock/royalties/imports/${record.id}/${action}`, body);
      onDecided(
        result,
        action === 'approve' ? 'Posting disetujui. Baris royalti dicocokkan ke pengajuan yang diterima.' : 'Posting ditolak; impor kembali ke pratinjau.',
      );
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const noteError = fieldErrorText(fieldErrorsByName(error).note);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4" onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-2xl space-y-4 overflow-y-auto rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          Setujui posting royalti {platformLabel(record.platform_key)}?
        </h2>
        <dl className="space-y-2">
          <Row term="File" testId="approve-file">
            {record.original_filename ? visibleText(record.original_filename) : label(IMPORT_KIND_LABELS, record.kind)}
          </Row>
          <Row term="Diimpor">
            {visibleText(record.created_by.display_name)}, {formatDateTime(record.created_at)}
          </Row>
          {record.requested_by ? (
            <Row term="Diajukan">
              {visibleText(record.requested_by.display_name)}, {formatDateTime(record.requested_at)}
            </Row>
          ) : null}
          <Row term="Baris" testId="approve-counts">
            OK {counts.OK ?? 0} · Error {counts.ERROR ?? 0} · Duplikat {counts.DUPLICATE ?? 0} · Dilewati {counts.SKIPPED ?? 0}
          </Row>
        </dl>
        <section aria-label="Total per mata uang" className="rounded-lg border border-white/10 p-3" data-testid="approve-totals">
          <p className="mb-2 text-xs text-slate-400">Yang akan diposting: baris OK, per mata uang. Bruto, potongan, dan neto tidak dijumlahkan.</p>
          <TotalsTable totals={record.totals ?? []} rowTestId="approve-total" cellPrefix="total" />
        </section>
        {record.overlapping_lines ? (
          <p className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" data-testid="approve-overlap">
            {overlapText(record.overlapping_lines)} Periksa barisnya sebelum menyetujui, atau tolak bila laporannya meliput penjualan yang sama.
          </p>
        ) : null}
        <p className="text-xs text-slate-400">
          Persetujuan memerlukan verifikasi MFA terbaru (paling lama 15 menit). Bila MFA Anda sudah lebih lama, Anda akan diminta masuk ulang lalu
          kembali ke dialog ini; setujui lagi setelahnya. Kode persetujuan: <code>{(record.approval_hash ?? '').slice(0, 12)}</code>
        </p>
        {own ? (
          <p className="text-sm text-amber-100">Anda yang mengimpor atau mengajukan posting ini: orang lain yang menyetujuinya. Anda tetap dapat menolaknya.</p>
        ) : null}
        {rejecting ? (
          <div>
            <label htmlFor={noteId} className={labelClass}>
              Alasan penolakan
            </label>
            <textarea
              id={noteId}
              className={inputClass}
              rows={3}
              maxLength={NOTE_MAX}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              aria-invalid={noteError ? true : undefined}
              aria-describedby={noteError ? `${noteId}-error` : undefined}
            />
            <FieldHint id={`${noteId}-error`} error={noteError} />
          </div>
        ) : null}
        {error && !noteError ? <ErrorBanner message={describeRoyaltyError(error)} /> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
            Batal
          </button>
          {rejecting ? (
            <button type="button" className={buttonClass.danger} onClick={() => void decide('reject')} disabled={busy || note.trim().length === 0}>
              {busy ? 'Mengirim…' : 'Kirim penolakan'}
            </button>
          ) : (
            <>
              <button type="button" className={buttonClass.danger} onClick={() => setRejecting(true)} disabled={busy}>
                Tolak posting…
              </button>
              {own ? null : (
                <button type="button" className={buttonClass.primary} onClick={() => void decide('approve')} disabled={busy || !record.approval_hash}>
                  {busy ? 'Mengirim…' : 'Setujui posting'}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
