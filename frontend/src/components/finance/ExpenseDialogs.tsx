'use client';

import { useRef, useState, type FormEvent, type ReactNode } from 'react';

import { api } from '@/lib/api';
import { jakartaToday } from '@/lib/clientFormat';
import { describeFinanceError, expenseName, financeFieldError } from '@/lib/financeFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { visibleText } from '@/lib/safeText';
import type { Expense, ExpenseMethod } from '@/lib/types';

import { QuoteDialog } from '../clients/QuoteDialog';
import { SelectField, TextField, useIntentKey } from '../kopi/fields';
import { buttonClass, ErrorBanner } from '../ui';
import { expenseApi } from './costs';
import { METHODS } from './ExpenseForm';

/** The API's limit for a reason, on one line. */
const REASON_MAX = 200;

interface DialogProps {
  expense: Expense;
  onClose: () => void;
  onDone: (expense: Expense) => void;
}

/** A step without anything to fill in: what it does, and one button. */
function ConfirmDialog({ expense, onClose, onDone, step, title, action, children }: DialogProps & { step: 'approve' | 'withdraw'; title: string; action: string; children: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancel = useRef<HTMLButtonElement>(null);

  async function confirm() {
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<Expense>(`${expenseApi(expense.id)}/${step}`));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={title} testId={`expense-${step}`} busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <>
          <p className="text-sm text-slate-300">{children}</p>
          {error ? <ErrorBanner message={describeFinanceError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void confirm()}>
              {busy ? 'Mengirim…' : action}
            </button>
          </div>
        </>
      )}
    </QuoteDialog>
  );
}

export function ApproveDialog({ own, ...props }: DialogProps & { own: boolean }) {
  const { expense } = props;
  return (
    <ConfirmDialog {...props} step="approve" title={`Setujui ${expenseName(expense)}?`} action="Setujui">
      {`Untuk ${expense.payee === null ? 'biaya kampanye ini' : visibleText(expense.payee)}, dicatat oleh ${visibleText(expense.recorded_by.display_name)}. Setelah disetujui, biaya ini mengurangi hasil bulan itu.${own ? ' Ini catatan Anda sendiri, dan itu ikut tercatat.' : ''} Meminta verifikasi ulang (MFA).`}
    </ConfirmDialog>
  );
}

export function WithdrawDialog(props: DialogProps) {
  return (
    <ConfirmDialog {...props} step="withdraw" title={`Tarik kembali ${expenseName(props.expense)}?`} action="Tarik kembali">
      Biaya ini tidak lagi menunggu persetujuan dan tidak pernah dihitung. Catatannya tetap tersimpan.
    </ConfirmDialog>
  );
}

/** A step that needs a reason, on one line. The key is sent where the command takes one; it is ignored elsewhere. */
function ReasonStep({ expense, onClose, onDone, step, title, action, children }: DialogProps & { step: 'decline' | 'reverse'; title: string; action: string; children: ReactNode }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key] = useIntentKey();
  const cancel = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const wrong = financeFieldError(error, 'reason');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<Expense>(`${expenseApi(expense.id)}/${step}`, { reason: reason.trim() }, { idempotencyKey: key }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={title} testId={`expense-${step}`} busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <form ref={form} className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
          <p className="text-sm text-slate-300">{children}</p>
          <TextField id="expense-reason" label="Alasan" value={reason} onChange={setReason} maxLength={REASON_MAX} required error={wrong} />
          {error && !wrong ? <ErrorBanner message={describeFinanceError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === ''}>
              {busy ? 'Mengirim…' : action}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}

export function DeclineDialog(props: DialogProps) {
  return (
    <ReasonStep {...props} step="decline" title={`Tolak ${expenseName(props.expense)}?`} action="Tolak biaya">
      Biaya ini tidak akan dihitung. Pencatatnya membaca alasan Anda. Meminta verifikasi ulang (MFA).
    </ReasonStep>
  );
}

export function ReverseDialog(props: DialogProps) {
  return (
    <ReasonStep {...props} step="reverse" title={`Balik ${expenseName(props.expense)}?`} action="Balik biaya">
      Untuk catatan yang salah. Tidak ada yang dihapus: biaya ini tetap tampil dengan alasannya dan tidak lagi dihitung. Bila bulannya sudah dikunci, pengurangannya masuk bulan berjalan.
      {props.expense.approval_required ? ' Biaya ini perlu persetujuan Owner, jadi membaliknya juga meminta verifikasi ulang (MFA).' : ''}
    </ReasonStep>
  );
}

export function PayDialog({ expense, onClose, onDone }: DialogProps) {
  const [paidOn, setPaidOn] = useState(() => jakartaToday());
  const [method, setMethod] = useState<ExpenseMethod>('TRANSFER');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const cancel = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);
  const wrong = financeFieldError(error, 'paid_on');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onDone(await api.post<Expense>(`${expenseApi(expense.id)}/pay`, { paid_on: paidOn, payment_method: method }));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <QuoteDialog title={`Tandai ${expenseName(expense)} sudah dibayar`} testId="expense-pay" busy={busy} onCancel={onClose} cancelButton={cancel}>
      {() => (
        <form ref={form} className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
          <p className="text-sm text-slate-300">Aplikasi tidak mengirim uang. Bayar dulu, lalu catat tanggal dan caranya di sini.</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField id="expense-pay-day" label="Tanggal bayar" type="date" value={paidOn} onChange={setPaidOn} error={wrong} />
            <SelectField id="expense-pay-method" label="Cara bayar" value={method} onChange={setMethod} options={METHODS} />
          </div>
          {error && !wrong ? <ErrorBanner message={describeFinanceError(error)} /> : null}
          <div className="flex justify-end gap-2">
            <button ref={cancel} type="button" className={buttonClass.secondary} disabled={busy} onClick={onClose}>
              Batal
            </button>
            <button type="submit" className={buttonClass.primary} disabled={busy || paidOn === ''}>
              {busy ? 'Menyimpan…' : 'Sudah dibayar'}
            </button>
          </div>
        </form>
      )}
    </QuoteDialog>
  );
}
