'use client';

import { useRouter, useSearchParams } from 'next/navigation';

import { describeFinanceError, expenseName } from '@/lib/financeFormat';
import { useApiResource } from '@/lib/hooks';
import { PERMISSIONS } from '@/lib/permissions';
import { isUuid } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { Expense } from '@/lib/types';

import { ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { COMPANY_KEY, costPlaces, expenseApi, expensePath } from './costs';
import { ExpenseForm } from './ExpenseForm';

/** A new cost, empty or a copy of an earlier one (`?copy=<id>`) that a person checks and sends. */
export function NewExpense() {
  const me = useMe();
  const router = useRouter();
  const params = useSearchParams();
  const places = costPlaces(me, PERMISSIONS.financeExpensesRecord);
  const asked = params.get('copy');
  const copy = isUuid(asked) && places.length > 0 ? asked : null;
  const source = useApiResource<Expense>(copy === null ? null : expenseApi(copy));

  if (places.length === 0) {
    return (
      <>
        <PageHeader title="Catat biaya" />
        <Forbidden message="Biaya dicatat oleh Owner dan Finance." />
      </>
    );
  }
  const wanted = source.data ? (source.data.business_unit_id ?? COMPANY_KEY) : params.get('unit');
  const place = places.find((item) => item.value === wanted)?.value ?? places[0]?.value ?? '';
  return (
    <div className="space-y-6">
      <PageHeader title="Catat biaya" description={source.data ? `Salinan dari ${expenseName(source.data)}. Periksa tanggal dan jumlahnya sebelum menyimpan.` : 'Foto struk atau PDF tagihannya bisa ditambahkan setelah disimpan.'} />
      {source.error ? <ErrorBanner message={describeFinanceError(source.error)} /> : null}
      {copy !== null && source.loading ? (
        <LoadingState label="Memuat biaya yang disalin…" />
      ) : (
        <Panel title="Isi biaya" titleId="expense-form-heading">
          <ExpenseForm places={places} place={place} copied={source.data} onRecorded={(expense) => router.push(`${expensePath(expense.id)}?new=1`)} />
        </Panel>
      )}
    </div>
  );
}
