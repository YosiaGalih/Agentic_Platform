'use client';

import Link from 'next/link';

import { formatDate, formatMonth, formatRupiah, jakartaToday } from '@/lib/clientFormat';
import { daysOf, describeFinanceError, EXPENSE_KIND_LABELS, expenseKindLabel, expenseName, expenseState, isMonth, paymentText } from '@/lib/financeFormat';
import { useApiResource } from '@/lib/hooks';
import { hasAnyBu, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import { EXPENSE_KINDS, type Expense, type ExpenseList as Found, type FinanceMonth } from '@/lib/types';

import { SelectField } from '../kopi/fields';
import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { useAddressValue } from './address';
import { COMPANY_KEY, costPlaces, expensePath, placeName } from './costs';
import { MONTHS_PATH } from './MonthSelect';

type View = 'ALL' | 'WAITING' | 'BILLS';
const VIEWS: readonly { value: View; label: string }[] = [
  { value: 'ALL', label: 'Semua biaya' },
  { value: 'BILLS', label: 'Tagihan belum dibayar' },
  { value: 'WAITING', label: 'Menunggu persetujuan' },
];
const KINDS = [{ value: '', label: 'Semua jenis' }, ...[...EXPENSE_KINDS, 'BAHAN' as const].map((value) => ({ value, label: EXPENSE_KIND_LABELS[value] }))];
/** What waits and what is unpaid is asked about over all months; costs month by month. */
const EVERY_MONTH = 'all';
const monthFor = (view: View) => (view === 'ALL' ? jakartaToday().slice(0, 7) : EVERY_MONTH);

function Row({ expense, today }: { expense: Expense; today: string }) {
  const me = useMe();
  const state = expenseState(expense, today);
  const about = [placeName(me, expense.business_unit_id), formatDate(expense.spent_on), expense.campaign === null ? paymentText(expense) : `kampanye ${visibleText(expense.campaign.name)}`];
  return (
    <li data-testid="expense-row">
      <Link href={expensePath(expense.id)} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/40 px-4 py-3 hover:bg-white/5" aria-label={expenseName(expense)}>
        <span className="min-w-0 flex-1 basis-56">
          <span className="block break-words font-medium text-white">{[expenseKindLabel(expense.kind), expense.payee === null ? null : visibleText(expense.payee)].filter(Boolean).join(' · ')}</span>
          <span className="mt-1 block break-words text-xs text-slate-400">{about.join(' · ')}</span>
        </span>
        <span className="flex items-center gap-3">
          <span className={expense.reversal === null ? 'whitespace-nowrap tabular-nums text-slate-100' : 'whitespace-nowrap tabular-nums text-slate-500 line-through'}>{formatRupiah(expense.amount)}</span>
          <Chip tone={state.tone}>{state.label}</Chip>
        </span>
      </Link>
    </li>
  );
}

function Sums({ found, view }: { found: Found; view: View }) {
  const parts = [
    view === 'WAITING' ? null : `${view === 'BILLS' ? 'Belum dibayar' : 'Terhitung'} ${formatRupiah(found.booked)}`,
    view === 'BILLS' || found.waiting === '0' ? null : `menunggu persetujuan ${formatRupiah(found.waiting)}`,
  ].filter((part) => part !== null);
  return parts.length === 0 ? null : (
    <p className="mb-3 text-sm text-slate-300" data-testid="expense-sums">
      {`${parts.join(', ').replace(/^m/, 'M')}.`}
    </p>
  );
}

/** Salaries, rent, bills and the costs of campaigns (docs/phase-9/DESIGN.md section 2), by unit, month and kind. */
export function ExpenseList() {
  const me = useMe();
  const readable = hasAnyBu(me, PERMISSIONS.financeRead);
  const [view, setView] = useAddressValue<View>('view', (value) => VIEWS.find((item) => item.value === value)?.value ?? 'ALL');
  const [month, setMonth] = useAddressValue('month', (value) => (isMonth(value) || value === EVERY_MONTH ? value : ''));
  const [unit, setUnit] = useAddressValue('unit', (value) => (value === COMPANY_KEY || isUuid(value) ? value : ''));
  const [kind, setKind] = useAddressValue('kind', (value) => KINDS.find((item) => item.value === value)?.value ?? '');
  const shown = month === '' ? monthFor(view) : month;
  const months = useApiResource<{ items: FinanceMonth[] }>(readable ? MONTHS_PATH : null);
  const page = useApiResource<Found>(
    readable ? '/api/v1/finance/expenses' : null,
    {
      view,
      kind: kind || undefined,
      business_unit_id: unit !== '' && unit !== COMPANY_KEY ? unit : undefined,
      company: unit === COMPANY_KEY ? true : undefined,
      ...(shown === EVERY_MONTH ? {} : daysOf(shown)),
    },
    { keepPreviousData: true },
  );

  if (!readable) {
    return (
      <>
        <PageHeader title="Biaya & tagihan" />
        <Forbidden message="Biaya dan tagihan terbuka bagi Owner, Finance, dan Auditor." />
      </>
    );
  }
  const known = months.data?.items.map((item) => item.month) ?? [];
  const today = jakartaToday();
  return (
    <div className="space-y-6">
      <PageHeader
        title="Biaya & tagihan"
        description="Gaji, sewa, listrik, langganan, dan biaya lain. Aplikasi hanya mencatat: uangnya tetap Anda bayar sendiri."
        actions={
          hasAnyBu(me, PERMISSIONS.financeExpensesRecord) ? (
            <Link href={`/finance/expenses/new${unit === '' ? '' : `?unit=${unit}`}`} className={buttonClass.primary}>
              Catat biaya
            </Link>
          ) : null
        }
      />
      <Panel title={VIEWS.find((item) => item.value === view)?.label ?? ''} titleId="expenses-heading">
        <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <SelectField
            id="expenses-view"
            label="Tampilkan"
            value={view}
            options={VIEWS}
            onChange={(next) => {
              setView(next);
              setMonth('');
            }}
          />
          <SelectField
            id="expenses-month"
            label="Bulan biaya"
            value={shown}
            onChange={setMonth}
            options={[{ value: EVERY_MONTH, label: 'Semua bulan' }, ...(shown === EVERY_MONTH || known.includes(shown) ? known : [shown, ...known]).map((value) => ({ value, label: formatMonth(value) }))]}
          />
          <SelectField id="expenses-unit" label="Unit" value={unit} onChange={setUnit} options={[{ value: '', label: 'Semua yang bisa Anda lihat' }, ...costPlaces(me, PERMISSIONS.financeRead)]} />
          <SelectField id="expenses-kind" label="Jenis" value={kind} onChange={setKind} options={KINDS} />
        </div>
        {page.error ? <ErrorBanner message={describeFinanceError(page.error)} /> : null}
        {page.loading && !page.data ? <LoadingState label="Memuat biaya…" /> : null}
        {page.data ? <Sums found={page.data} view={view} /> : null}
        {page.data?.items.length === 0 ? <EmptyState>{view === 'WAITING' ? 'Tidak ada yang menunggu persetujuan.' : view === 'BILLS' ? 'Tidak ada tagihan yang belum dibayar.' : 'Belum ada biaya yang dicatat.'}</EmptyState> : null}
        <ul className="space-y-2">
          {page.data?.items.map((expense) => (
            <Row key={expense.id} expense={expense} today={today} />
          ))}
        </ul>
        {page.data?.truncated ? <p className="mt-2 text-xs text-slate-500">Hanya 500 biaya yang tampil; jumlahnya tetap menghitung semuanya. Persempit dengan bulan atau jenis.</p> : null}
      </Panel>
    </div>
  );
}
