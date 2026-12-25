'use client';

import { useRef, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError, differenceText, formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiAmounts, KopiDayClose, KopiMaybeAmounts } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner } from '../ui';
import { useIntentKey } from './fields';

export const METHODS = [
  { key: 'cash', label: 'Tunai' },
  { key: 'qris', label: 'QRIS' },
  { key: 'transfer', label: 'Transfer' },
] as const;

/**
 * Confirms the close of one business date (DESIGN section 5.7). The API takes it with an MFA step-up of at most
 * 15 minutes, checks the open and unpaid orders and the note again, and computes every difference itself; the
 * dialog only shows what the preview said. One Idempotency-Key per dialog, so a retry closes once.
 */
export function DayCloseDialog({
  businessUnitId,
  businessDate,
  isCurrentDay,
  cutoffHour,
  counted,
  differences,
  note,
  onCancel,
  onClosed,
}: {
  businessUnitId: string;
  businessDate: string;
  /** The date is the unit's current business date: closing it stops every sale until the cut-off. */
  isCurrentDay: boolean;
  cutoffHour: number | null;
  counted: KopiAmounts;
  differences: KopiMaybeAmounts | null;
  note: string;
  onCancel: () => void;
  onClosed: (close: KopiDayClose) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key] = useIntentKey();
  const cancel = useRef<HTMLButtonElement>(null);

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      const body = { business_unit_id: businessUnitId, business_date: businessDate, counted, ...(note.trim() ? { note } : {}) };
      onClosed(await api.post<KopiDayClose>('/api/v1/kopi/day-closes', body, { idempotencyKey: key }));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Tutup hari usaha ${businessDate}`} testId="kopi-day-close-dialog" busy={busy} onCancel={onCancel} cancelButton={cancel}>
      {() => (
        <div className="space-y-4 text-sm">
          <p className="text-slate-300">
            Hari usaha yang sudah ditutup tidak bisa dibuka lagi: pembayaran, refund dan kas laci tanggal itu terkunci, dan koreksinya dicatat di hari usaha berjalan.
          </p>
          {isCurrentDay ? (
            <p className="rounded border border-amber-500/40 bg-amber-500/10 p-2 text-amber-200" data-testid="kopi-day-close-current">
              {`Ini hari usaha berjalan: setelah ditutup, tidak ada pesanan, pembayaran, refund atau kas laci yang bisa dicatat sampai hari usaha berikutnya dimulai ${
                cutoffHour === null ? '(jam pergantian hari di Pengaturan Kopi)' : `pukul ${String(cutoffHour).padStart(2, '0')}.00 WIB`
              }.`}
            </p>
          ) : null}
          <ul className="space-y-1">
            {METHODS.map((method) => (
              <li key={method.key} className="flex justify-between gap-3">
                <span className="text-slate-400">{method.label}</span>
                <span className="text-white">{`${formatValue(counted[method.key])} · ${differenceText(differences?.[method.key] ?? null)}`}</span>
              </li>
            ))}
          </ul>
          {note.trim() ? <p className="whitespace-pre-line text-slate-300">{visibleText(note)}</p> : null}
          {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onCancel}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void submit()}>
              {busy ? 'Menutup…' : 'Tutup hari'}
            </button>
          </div>
        </div>
      )}
    </QuoteDialog>
  );
}
