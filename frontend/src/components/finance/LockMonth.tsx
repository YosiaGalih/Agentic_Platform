'use client';

import { useRef, useState } from 'react';

import { api } from '@/lib/api';
import { formatMonth } from '@/lib/clientFormat';
import { describeFinanceError } from '@/lib/financeFormat';
import { formatDateTime } from '@/lib/format';
import { visibleText } from '@/lib/safeText';
import type { FinanceMonth } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { buttonClass, ErrorBanner, Panel } from '../ui';
import { useAddressValue } from './address';
import { MONTHS_PATH } from './MonthSelect';

function LockDialog({ month, onClose, onLocked }: { month: string; onClose: () => void; onLocked: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancel = useRef<HTMLButtonElement>(null);
  const name = formatMonth(month);

  async function lock() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<FinanceMonth>(`${MONTHS_PATH}/${month}/lock`);
      onLocked();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Kunci ${name}?`} testId="finance-lock" busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <>
          <p className="text-sm text-slate-300">
            {`Setelah dikunci, ${name} tidak menerima biaya atau tanggal bayar lagi, dan tidak bisa dibuka kembali. Koreksi sesudahnya dihitung di bulan yang sedang berjalan.`}
          </p>
          <p className="text-xs text-slate-400">Mengunci meminta verifikasi ulang (MFA).</p>
          {error ? <ErrorBanner message={describeFinanceError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void lock()}>
              {busy ? 'Mengunci…' : `Kunci ${name}`}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}

/** Whether the month still takes costs. The Owner closes it once it is over and nothing in it waits. */
export function LockMonth({ month, mayLock, onChanged }: { month: FinanceMonth; mayLock: boolean; onChanged: () => void }) {
  const [asked, setAsked] = useAddressValue('do', (value) => (value === 'lock' ? 'lock' : ''));
  const name = formatMonth(month.month);
  const locked = month.locked_at !== null;
  const text = locked
    ? `${name} sudah dikunci${month.locked_by === null ? '' : ` oleh ${visibleText(month.locked_by.display_name)}`}, ${formatDateTime(month.locked_at)}. Koreksi dihitung di bulan berjalan.`
    : !month.over
      ? `${name} masih berjalan. Bulan baru bisa dikunci setelah selesai.`
      : month.waits
        ? `${name} belum bisa dikunci: masih ada biaya yang menunggu persetujuan.`
        : `${name} masih menerima biaya. Kunci setelah semua biayanya tercatat. Yang dikunci hanya biayanya; royalti dan pembayaran klien masih bisa mengubah hasil bulan itu.`;
  return (
    <Panel title="Kunci bulan" titleId="finance-lock-heading">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 flex-1 basis-64 text-sm text-slate-300" data-testid="finance-lock-state">
          {text}
        </p>
        {mayLock && !locked && month.over && !month.waits ? (
          <button type="button" className={buttonClass.secondary} onClick={() => setAsked('lock')}>
            {`Kunci ${name}…`}
          </button>
        ) : null}
      </div>
      {asked === 'lock' && mayLock && !locked ? (
        <LockDialog
          month={month.month}
          onClose={() => setAsked('')}
          onLocked={() => {
            setAsked('');
            onChanged();
          }}
        />
      ) : null}
    </Panel>
  );
}
