'use client';

import Link from 'next/link';
import { useState } from 'react';

import { formatMonth, formatRupiah, monthsBefore } from '@/lib/clientFormat';
import { COMPANY, describeFinanceError, expenseKindLabel } from '@/lib/financeFormat';
import { useApiResource } from '@/lib/hooks';
import { canFinance, hasAnyBu, hasGlobal, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { FinanceKindAmount, FinanceMonth, FinanceStatement, FinanceWaiting, UnitStatement } from '@/lib/types';

import { ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { useAddressMonth } from './address';
import { CsvButton } from './CsvButton';
import { AskedAmount, Currencies, LineTable, SourcesDialog, WithoutNet, type AskedFigure } from './Figures';
import { LockMonth } from './LockMonth';
import { costsHref, linkClass } from './links';
import { MONTHS_PATH, MonthSelect } from './MonthSelect';

function Waiting({ waiting, unit }: { waiting: FinanceWaiting; unit: string }) {
  if (waiting.count === 0) {
    return null;
  }
  return (
    <p className="text-sm text-amber-200" data-testid="finance-waiting">
      {`${waiting.count} biaya, ${formatRupiah(waiting.amount)}, menunggu persetujuan dan belum dihitung. `}
      <Link href={costsHref({ unit, view: 'WAITING' })} className={linkClass}>
        Lihat
      </Link>
    </p>
  );
}

function Kinds({ kinds, month, unit }: { kinds: readonly FinanceKindAmount[]; month: string; unit: string }) {
  if (kinds.length === 0) {
    return null;
  }
  return (
    <div className="text-sm">
      <h3 className="text-xs font-medium uppercase tracking-wide text-slate-400">Biaya menurut jenis</h3>
      <ul className="mt-1 grid gap-x-6 sm:grid-cols-2">
        {kinds.map((row) => (
          <li key={row.kind} className="flex justify-between gap-3 py-0.5">
            <span className="text-slate-300">{expenseKindLabel(row.kind)}</span>
            <span className="tabular-nums text-slate-100">{formatRupiah(row.amount)}</span>
          </li>
        ))}
      </ul>
      <Link href={costsHref({ month, unit })} className={`mt-1 inline-block ${linkClass}`}>
        Lihat semua biayanya
      </Link>
    </div>
  );
}

function UnitResult({ unit, month, mayRecord, onAsk }: { unit: UnitStatement; month: string; mayRecord: boolean; onAsk: (figure: AskedFigure) => void }) {
  const name = visibleText(unit.name);
  return (
    <Panel title={name} titleId={`finance-${unit.business_unit_id}`} data-testid="finance-unit" data-unit={unit.code}>
      <div className="space-y-3">
        <LineTable caption={`Hasil ${name}`} lines={unit.lines} month={month} unitId={unit.business_unit_id} totals={[{ label: 'Hasil operasional', amount: unit.result, previous: unit.previous_result }]} onAsk={onAsk} />
        {unit.costs_recorded ? null : (
          <p className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100" data-testid="finance-no-costs">
            <strong>Biaya belum dicatat.</strong> Gaji, sewa, listrik, dan biaya lain di bulan ini belum ada, jadi hasil ini terlihat lebih baik dari yang sebenarnya.{' '}
            {mayRecord ? (
              <Link href={`/finance/expenses/new?unit=${unit.business_unit_id}`} className={linkClass}>
                Catat biaya
              </Link>
            ) : null}
          </p>
        )}
        {unit.costs_recorded && !unit.previous_costs_recorded ? (
          <p className="text-sm text-amber-200" data-testid="finance-no-costs-before">
            {`Biaya ${formatMonth(monthsBefore(month, 1))} belum dicatat, jadi jangan dibandingkan langsung.`}
          </p>
        ) : null}
        <Waiting waiting={unit.waiting} unit={unit.business_unit_id} />
        <Currencies rows={unit.other_currencies} what="Royalti dalam mata uang lain, tidak dijumlahkan" />
        <WithoutNet rows={unit.royalties_without_net} />
        <Kinds kinds={unit.costs} month={month} unit={unit.business_unit_id} />
      </div>
    </Panel>
  );
}

/**
 * What each unit earned in a month beside the month before (docs/phase-9/DESIGN.md sections 3 and 5). There is no sum over
 * the units: they count a sale at different moments. Every figure opens the records it was made of.
 */
export function FinanceHome() {
  const me = useMe();
  const readable = hasAnyBu(me, PERMISSIONS.financeRead);
  const [month, setMonth] = useAddressMonth();
  const [asked, setAsked] = useState<AskedFigure | null>(null);
  const months = useApiResource<{ items: FinanceMonth[] }>(readable ? MONTHS_PATH : null, undefined, { keepPreviousData: true });
  const page = useApiResource<FinanceStatement>(readable ? '/api/v1/finance/statement' : null, { month });

  if (!readable) {
    return (
      <>
        <PageHeader title="Keuangan" />
        <Forbidden message="Keuangan terbuka bagi Owner, Finance, dan Auditor." />
      </>
    );
  }
  const data = page.data;
  const about = months.data?.items.find((item) => item.month === month);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Keuangan"
        description="Hasil setiap unit dalam satu bulan, untuk mengambil keputusan. Ini bukan laporan pajak."
        actions={
          <div className="flex flex-wrap items-end gap-3">
            <MonthSelect id="finance-month" months={months.data?.items} value={month} onChange={setMonth} />
            <CsvButton path="/api/v1/finance/statement.csv" query={{ month }} fallbackName={`hasil-${month}.csv`} />
          </div>
        }
      />
      {page.error ? <ErrorBanner message={describeFinanceError(page.error)} /> : null}
      {page.loading ? <LoadingState label="Menghitung hasil…" /> : null}
      {data ? (
        <>
          {data.running ? <p className="text-sm text-amber-200">{`${formatMonth(month)} belum selesai, jadi jangan dibandingkan langsung dengan sebulan penuh.`}</p> : null}
          {data.units.map((unit) => (
            <UnitResult key={unit.business_unit_id} unit={unit} month={month} mayRecord={canFinance(me, PERMISSIONS.financeExpensesRecord, unit.business_unit_id)} onAsk={setAsked} />
          ))}
          {data.units.length > 1 ? <p className="text-sm text-slate-400">Hasil ketiga unit tidak dijumlahkan karena cara menghitung penjualannya berbeda. Uang masuk dan keluar gabungan ada di Arus Kas.</p> : null}
          {data.company ? (
            <Panel title={`Biaya ${COMPANY.toLowerCase()}`} titleId="finance-company" data-testid="finance-company">
              <div className="space-y-3">
                <p className="text-sm text-slate-300">
                  Biaya untuk semua unit sekaligus:{' '}
                  <AskedAmount figure={{ line: 'COSTS', title: 'Biaya bersama', month, unitId: null }} amount={data.company.amount} open={data.company.sources && data.company.amount !== '0'} onAsk={setAsked} />
                  {`. Bulan sebelumnya ${formatRupiah(data.company.previous)}. Tidak mengurangi hasil unit mana pun di atas.`}
                </p>
                <Waiting waiting={data.company.waiting} unit="company" />
                <Kinds kinds={data.company.costs} month={month} unit="company" />
              </div>
            </Panel>
          ) : null}
        </>
      ) : null}
      {about ? (
        <LockMonth
          key={month}
          month={about}
          mayLock={hasGlobal(me, PERMISSIONS.financePeriodsClose)}
          onChanged={() => {
            months.reload();
            page.reload();
          }}
        />
      ) : null}
      {asked ? <SourcesDialog figure={asked} onClose={() => setAsked(null)} /> : null}
    </div>
  );
}
