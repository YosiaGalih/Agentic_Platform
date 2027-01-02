'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useState, type ReactNode } from 'react';

import { formatDate, formatRupiah, jakartaToday } from '@/lib/clientFormat';
import { describeFinanceError, expenseEventLabel, expenseKindLabel, expenseMethodLabel, expenseState } from '@/lib/financeFormat';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { openPaths } from '@/lib/nav';
import { canForUnit, hasAnyBu, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Expense, Me } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { useAddressValue } from './address';
import { expenseApi, placeName } from './costs';
import { ApproveDialog, DeclineDialog, PayDialog, ReverseDialog, WithdrawDialog } from './ExpenseDialogs';
import { ExpenseProofs } from './ExpenseProofs';

type Step = 'approve' | 'decline' | 'withdraw' | 'pay' | 'reverse';
const STEPS: readonly Step[] = ['approve', 'decline', 'withdraw', 'pay', 'reverse'];

/** What this person can do with the cost as it is now. The API checks all of it again. */
function stepsFor(me: Me, expense: Expense): Set<Step> {
  const may = (permission: string) => canForUnit(me, permission, expense.business_unit_id);
  const records = may(PERMISSIONS.financeExpensesRecord);
  const decides = may(PERMISSIONS.financeExpensesApprove);
  const own = expense.recorded_by.id === me.user.id;
  const open = new Set<Step>();
  if (expense.status === 'WAITING') {
    if (decides && (!own || isGlobalOwner(me))) {
      open.add('approve').add('decline');
    }
    if (records && own) {
      open.add('withdraw');
    }
  } else if (expense.status === 'BOOKED' && expense.reversal === null) {
    if (records && expense.paid_on === null) {
      open.add('pay');
    }
    if (records && (decides || !expense.approval_required)) {
      open.add('reverse');
    }
  }
  return open;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-slate-400">{label}</dt>
      <dd className="break-words text-sm text-slate-100">{children}</dd>
    </div>
  );
}

function Facts({ expense, me }: { expense: Expense; me: Me }) {
  const { campaign } = expense;
  return (
    <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <Fact label="Jumlah">{formatRupiah(expense.amount)}</Fact>
      <Fact label="Jenis">{expenseKindLabel(expense.kind)}</Fact>
      <Fact label="Unit">{placeName(me, expense.business_unit_id)}</Fact>
      <Fact label="Tanggal biaya">{formatDate(expense.spent_on)}</Fact>
      <Fact label="Pembayaran">{expense.paid_on === null ? `Belum dibayar, jatuh tempo ${formatDate(expense.due_on)}` : `${formatDate(expense.paid_on)}, ${expenseMethodLabel(expense.payment_method)}`}</Fact>
      <Fact label="Dibayar ke">{expense.payee === null ? 'tidak dicatat' : visibleText(expense.payee)}</Fact>
      {campaign ? <Fact label="Kampanye">{openPaths(me).has('/marketing/campaigns') ? <Link href={`/marketing/campaigns/${campaign.id}`} className="text-violet-300 hover:underline">{visibleText(campaign.name)}</Link> : visibleText(campaign.name)}</Fact> : null}
      {expense.note ? <Fact label="Catatan">{visibleText(expense.note)}</Fact> : null}
    </dl>
  );
}

/** What happened to it, the first thing first. Nothing is ever taken out of this list. */
function History({ expense }: { expense: Expense }) {
  const steps = [
    { key: 'recorded', text: 'Dicatat', by: expense.recorded_by, at: expense.recorded_at, note: null as string | null },
    ...expense.events.map((event, index) => ({ key: `${event.kind}:${index}`, text: `${expenseEventLabel(event.kind)}${event.own_request ? ' (biaya yang dicatatnya sendiri)' : ''}`, by: event.by, at: event.at, note: event.note })),
    ...(expense.reversal === null ? [] : [{ key: 'reversed', text: `Dibalik, dikurangkan dari ${formatDate(expense.reversal.spent_on)}`, by: expense.reversal.by, at: expense.reversal.at, note: expense.reversal.reason }]),
  ];
  return (
    <Panel title="Riwayat" titleId="expense-history-heading">
      <ol className="divide-y divide-white/5">
        {steps.map((step) => (
          <li key={step.key} className="py-2 text-sm" data-testid="expense-event">
            <p className="text-slate-100">{step.text}</p>
            {step.note === null ? null : <p className="break-words text-slate-300">{visibleText(step.note)}</p>}
            <p className="text-xs text-slate-400">{`${visibleText(step.by.display_name)}, ${formatDateTime(step.at)}`}</p>
          </li>
        ))}
      </ol>
    </Panel>
  );
}

const DONE: Record<Step, string> = {
  approve: 'Biaya disetujui dan sekarang dihitung.',
  decline: 'Biaya ditolak.',
  withdraw: 'Biaya ditarik kembali.',
  pay: 'Dicatat sudah dibayar.',
  reverse: 'Biaya dibalik dan tidak lagi dihitung.',
};

/** One cost: what it is, what is still to be done about it, its proofs and its history. */
export function ExpenseView({ id }: { id: string }) {
  const me = useMe();
  const params = useSearchParams();
  const readable = hasAnyBu(me, PERMISSIONS.financeRead);
  const page = useApiResource<Expense>(readable && isUuid(id) ? expenseApi(id) : null);
  const [changed, setChanged] = useState<Expense | null>(null);
  const [step, setStep] = useAddressValue<Step | ''>('do', (value) => STEPS.find((known) => known === value) ?? '');
  const [done, setDone] = useState<string | null>(null);
  const expense = changed ?? page.data;

  if (!me || !readable) {
    return (
      <>
        <PageHeader title="Biaya" />
        <Forbidden message="Biaya terbuka bagi Owner, Finance, dan Auditor." />
      </>
    );
  }
  if (!isUuid(id)) {
    return <ErrorBanner message="Biaya ini tidak ditemukan." />;
  }
  if (!expense) {
    return page.error ? <ErrorBanner message={describeFinanceError(page.error)} /> : <LoadingState label="Memuat biaya…" />;
  }
  const state = expenseState(expense, jakartaToday());
  const steps = stepsFor(me, expense);
  const mayRecord = canForUnit(me, PERMISSIONS.financeExpensesRecord, expense.business_unit_id);
  const dialog = {
    expense,
    onClose: () => setStep(''),
    onDone: (next: Expense) => {
      if (step !== '') {
        setDone(DONE[step]);
      }
      setStep('');
      setChanged(next);
    },
  };
  const button = (name: Step, label: string, style: string = buttonClass.secondary) =>
    steps.has(name) ? (
      <button
        type="button"
        className={style}
        onClick={() => {
          setDone(null);
          setStep(name);
        }}
      >
        {label}
      </button>
    ) : null;
  const recorded = params.get('new') === '1' && changed === null;

  return (
    <div className="space-y-6">
      <PageHeader title={`${expenseKindLabel(expense.kind)} ${formatRupiah(expense.amount)}`} actions={<Chip tone={state.tone}>{state.label}</Chip>} />
      {recorded ? <SuccessBanner message={expense.status === 'WAITING' ? 'Dicatat. Biaya ini menunggu persetujuan Owner sebelum dihitung.' : 'Dicatat. Tambahkan foto struk atau PDF tagihannya di bawah bila ada.'} /> : null}
      {done ? <SuccessBanner message={done} /> : null}
      <Panel title="Isi biaya" titleId="expense-facts-heading">
        <div className="space-y-4">
          <Facts expense={expense} me={me} />
          <div className="flex flex-wrap justify-end gap-2" data-testid="expense-actions">
            {button('approve', 'Setujui…', buttonClass.primary)}
            {button('decline', 'Tolak…')}
            {button('withdraw', 'Tarik kembali…')}
            {button('pay', 'Tandai sudah dibayar…', buttonClass.primary)}
            {mayRecord && expense.campaign === null ? (
              <Link href={`/finance/expenses/new?copy=${expense.id}`} className={buttonClass.secondary}>
                Salin untuk bulan ini
              </Link>
            ) : null}
            {button('reverse', 'Balik…')}
          </div>
        </div>
      </Panel>
      <ExpenseProofs expense={expense} writable={mayRecord} onChanged={setChanged} />
      <History expense={expense} />
      {step === 'approve' && steps.has(step) ? <ApproveDialog {...dialog} own={expense.recorded_by.id === me.user.id} /> : null}
      {step === 'decline' && steps.has(step) ? <DeclineDialog {...dialog} /> : null}
      {step === 'withdraw' && steps.has(step) ? <WithdrawDialog {...dialog} /> : null}
      {step === 'pay' && steps.has(step) ? <PayDialog {...dialog} /> : null}
      {step === 'reverse' && steps.has(step) ? <ReverseDialog {...dialog} /> : null}
    </div>
  );
}
