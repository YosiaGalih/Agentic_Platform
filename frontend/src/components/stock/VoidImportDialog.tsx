'use client';

import Link from 'next/link';
import { useId, useRef, useState, type KeyboardEvent } from 'react';

import { api, fieldErrorsByName } from '@/lib/api';
import { fieldErrorText } from '@/lib/fieldErrors';
import { useFocusTrap } from '@/lib/focus';
import { describeRoyaltyError } from '@/lib/royaltyFormat';
import { visibleText } from '@/lib/safeText';
import { platformLabel } from '@/lib/stockFormat';
import type { RoyaltyDependentDuplicates, RoyaltyImport } from '@/lib/types';

import { buttonClass, ErrorBanner, FieldHint, inputClass, labelClass } from '../ui';
import { TotalsTable } from './ImportPreview';

/** The API's limit for a void reason. */
const REASON_MAX = 500;

/**
 * Lines of later posted imports flagged DUPLICATE only because of this import's lines: a void cannot count
 * them again (their own import's approved totals would change), so they count nowhere until that import is
 * voided and imported again. Each import is a link; its filename is untrusted text.
 */
function DependentDuplicates({ dependents }: { dependents: RoyaltyDependentDuplicates[] }) {
  const lines = dependents.reduce((sum, dependent) => sum + dependent.lines, 0);
  return (
    <div className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" data-testid="void-dependents">
      <p>
        {lines} baris di {dependents.length} impor lain yang sudah diposting tercatat sebagai duplikat impor ini. Setelah void, baris
        itu tidak dihitung di laporan mana pun sampai impor tersebut juga di-void lalu diimpor ulang.
      </p>
      <ul className="mt-1 list-disc pl-5">
        {dependents.map((dependent) => (
          <li key={dependent.import_id}>
            <Link className="underline" href={`/stock/royalties/${dependent.import_id}`}>
              {dependent.original_filename ? visibleText(dependent.original_filename) : 'Impor tanpa nama file'} ({dependent.lines} baris)
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Voids a posted import (DESIGN section 5.8): its lines stay stored but leave every report; a correction is a
 * void and a new import. Needs a reason and an MFA step-up of at most 15 minutes (the address names this
 * dialog, so the step-up returns to it); the first focus is on "Batal". When later posted imports carry
 * duplicates of these lines only, it names them first.
 */
export function VoidImportDialog({
  record,
  onCancel,
  onVoided,
}: {
  record: RoyaltyImport;
  onCancel: () => void;
  onVoided: (result: RoyaltyImport) => void;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const titleId = useId();
  const reasonId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  useFocusTrap(panel, cancelButton);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape' && !busy) {
      event.stopPropagation();
      onCancel();
    }
  }

  async function confirm() {
    setBusy(true);
    setError(undefined);
    try {
      onVoided(await api.post<RoyaltyImport>(`/api/v1/stock/royalties/imports/${record.id}/void`, { reason: reason.trim() }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const reasonError = fieldErrorText(fieldErrorsByName(error).reason);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/70 p-4" onKeyDown={onKeyDown}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-xl space-y-4 overflow-y-auto rounded-xl border border-white/10 bg-slate-900 p-6 shadow-2xl"
      >
        <h2 id={titleId} className="text-lg font-semibold text-white">
          Void impor royalti {platformLabel(record.platform_key)}?
        </h2>
        <p className="text-sm text-slate-300">
          {record.original_filename ? <>File {visibleText(record.original_filename)}. </> : null}
          Baris impor ini tetap tersimpan tetapi keluar dari laporan dan dari royalti item. Tidak bisa dibatalkan; koreksi dilakukan dengan impor ulang.
        </p>
        {record.totals ? <TotalsTable totals={record.totals} rowTestId="void-total" cellPrefix="void-total" /> : null}
        {record.dependent_duplicates?.length ? <DependentDuplicates dependents={record.dependent_duplicates} /> : null}
        <div>
          <label htmlFor={reasonId} className={labelClass}>
            Alasan void
          </label>
          <textarea
            id={reasonId}
            className={inputClass}
            rows={3}
            maxLength={REASON_MAX}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            aria-invalid={reasonError ? true : undefined}
            aria-describedby={reasonError ? `${reasonId}-error` : undefined}
          />
          <FieldHint id={`${reasonId}-error`} error={reasonError} />
        </div>
        <p className="text-xs text-slate-400">Void memerlukan verifikasi MFA terbaru (paling lama 15 menit).</p>
        {error && !reasonError ? <ErrorBanner message={describeRoyaltyError(error)} /> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <button ref={cancelButton} type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
            Batal
          </button>
          <button type="button" className={buttonClass.danger} onClick={() => void confirm()} disabled={busy || reason.trim().length === 0}>
            {busy ? 'Mengirim…' : 'Void impor'}
          </button>
        </div>
      </div>
    </div>
  );
}
