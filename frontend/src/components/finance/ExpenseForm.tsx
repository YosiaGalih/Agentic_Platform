'use client';

import { useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { jakartaToday, monthsBefore, monthsBetween, parseRupiahInput, rupiahPreview } from '@/lib/clientFormat';
import { describeFinanceError, EXPENSE_KIND_LABELS, EXPENSE_METHOD_LABELS, financeFieldError, sameDayIn } from '@/lib/financeFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import { EXPENSE_KINDS, EXPENSE_METHODS, type Expense, type ExpenseKind, type ExpenseMethod } from '@/lib/types';

import { localFieldError, SelectField, TextField, useIntentKey } from '../kopi/fields';
import { buttonClass, ErrorBanner } from '../ui';
import { COMPANY_KEY, type CostPlace } from './costs';

const PAYEE_MAX = 120;
const NOTE_MAX = 300;

const KINDS = EXPENSE_KINDS.map((value) => ({ value, label: EXPENSE_KIND_LABELS[value] }));
export const METHODS = EXPENSE_METHODS.map((value) => ({ value, label: EXPENSE_METHOD_LABELS[value] }));

/** The same cost once more, in this month: everything but the day it was paid. A bill keeps the time it leaves to pay. */
function from(copied: Expense | undefined, today: string) {
  const month = today.slice(0, 7);
  const later = copied === undefined ? 0 : monthsBetween(copied.spent_on.slice(0, 7), month);
  return {
    kind: EXPENSE_KINDS.find((kind) => kind === copied?.kind) ?? ('GAJI' as ExpenseKind),
    amount: copied?.amount ?? '',
    spentOn: copied === undefined ? today : sameDayIn(month, copied.spent_on),
    dueOn: copied?.due_on ? sameDayIn(monthsBefore(copied.due_on.slice(0, 7), -later), copied.due_on) : '',
    bill: copied !== undefined && copied.due_on !== null,
    method: EXPENSE_METHODS.find((method) => method === copied?.payment_method) ?? ('TRANSFER' as ExpenseMethod),
    payee: copied?.payee ?? '',
    note: copied?.note ?? '',
  };
}

/** One cost, once: a second press or a retry after a lost answer sends the same key. A copied cost is sent by a person too. */
export function ExpenseForm({ places, place: first, copied, onRecorded }: { places: readonly CostPlace[]; place: string; copied?: Expense; onRecorded: (expense: Expense) => void }) {
  const [today] = useState(() => jakartaToday());
  const [start] = useState(() => from(copied, today));
  const [place, setPlace] = useState(first);
  const [kind, setKind] = useState<ExpenseKind>(start.kind);
  const [amount, setAmount] = useState(start.amount);
  const [spentOn, setSpentOn] = useState(start.spentOn);
  const [bill, setBill] = useState(start.bill);
  const [dueOn, setDueOn] = useState(start.dueOn);
  const [paidOn, setPaidOn] = useState(today);
  const [method, setMethod] = useState<ExpenseMethod>(start.method);
  const [payee, setPayee] = useState(start.payee);
  const [note, setNote] = useState(start.note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const form = useRef<HTMLFormElement>(null);
  useFocusFirstInvalid(form, error);

  const digits = parseRupiahInput(amount);
  const wrong = {
    amount: financeFieldError(error, 'amount'),
    spentOn: financeFieldError(error, 'spent_on'),
    dueOn: financeFieldError(error, 'due_on'),
    paidOn: financeFieldError(error, 'paid_on'),
    payee: financeFieldError(error, 'payee'),
    note: financeFieldError(error, 'note'),
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!digits) {
      setError(localFieldError('amount'));
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const recorded = await api.post<Expense>(
        '/api/v1/finance/expenses',
        {
          business_unit_id: place === COMPANY_KEY ? null : place,
          kind,
          amount: digits,
          spent_on: spentOn,
          due_on: bill ? dueOn || null : null,
          paid_on: bill ? null : paidOn || null,
          payment_method: bill ? null : method,
          payee: payee.trim() || null,
          note: note.trim() || null,
        },
        { idempotencyKey: key },
      );
      renewKey();
      onRecorded(recorded);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form ref={form} className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField id="expense-place" label="Untuk unit" value={place} onChange={setPlace} options={places} error={financeFieldError(error, 'business_unit_id')} />
        <SelectField id="expense-kind" label="Jenis biaya" value={kind} onChange={setKind} options={KINDS} error={financeFieldError(error, 'kind')} />
        <TextField id="expense-amount" label="Jumlah (Rp)" value={amount} onChange={setAmount} inputMode="numeric" hint={rupiahPreview(amount)} error={wrong.amount} />
        <TextField id="expense-spent-on" label="Tanggal biaya" type="date" value={spentOn} onChange={setSpentOn} hint="Menentukan bulan hasilnya. Sewa Januari dicatat di Januari, walau dibayar lebih awal." error={wrong.spentOn} />
      </div>
      <fieldset className="space-y-3 rounded-lg border border-white/10 p-3">
        <legend className="px-1 text-sm text-slate-300">Pembayaran</legend>
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-slate-200">
          <label className="inline-flex items-center gap-2">
            <input type="radio" name="expense-paid" checked={!bill} onChange={() => setBill(false)} />
            Sudah dibayar
          </label>
          <label className="inline-flex items-center gap-2">
            <input type="radio" name="expense-paid" checked={bill} onChange={() => setBill(true)} />
            Belum dibayar (tagihan)
          </label>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          {bill ? (
            <TextField id="expense-due-on" label="Jatuh tempo" type="date" value={dueOn} onChange={setDueOn} error={wrong.dueOn} />
          ) : (
            <>
              <TextField id="expense-paid-on" label="Tanggal bayar" type="date" value={paidOn} onChange={setPaidOn} error={wrong.paidOn} />
              <SelectField id="expense-method" label="Cara bayar" value={method} onChange={setMethod} options={METHODS} error={financeFieldError(error, 'payment_method')} />
            </>
          )}
        </div>
      </fieldset>
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField id="expense-payee" label="Dibayar ke" value={payee} onChange={setPayee} maxLength={PAYEE_MAX} hint="Orang atau perusahaan yang menerima uangnya." error={wrong.payee} />
        <TextField id="expense-note" label={kind === 'LAIN_LAIN' ? 'Catatan (wajib)' : 'Catatan (boleh kosong)'} value={note} onChange={setNote} maxLength={NOTE_MAX} error={wrong.note} />
      </div>
      <ul className="list-disc space-y-1 pl-5 text-xs text-slate-400">
        <li>Biaya di atas Rp 2.000.000 menunggu persetujuan Owner. Memecahnya menjadi beberapa catatan tidak mengubah itu.</li>
        <li>Jangan catat lagi di sini: belanja bahan (pakai Penerimaan Barang), uang yang keluar dari laci kasir, potongan marketplace, dan biaya kampanye. Semuanya sudah dihitung.</li>
      </ul>
      {error && !Object.values(wrong).some(Boolean) ? <ErrorBanner message={describeFinanceError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy || amount.trim() === ''}>
          {busy ? 'Menyimpan…' : 'Catat biaya'}
        </button>
      </div>
    </form>
  );
}
