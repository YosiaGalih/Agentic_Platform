'use client';

import Link from 'next/link';
import { useState } from 'react';

import { formatMonth, formatRupiah } from '@/lib/clientFormat';
import { describeFinanceError } from '@/lib/financeFormat';
import { useApiResource } from '@/lib/hooks';
import { hasAnyBu, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { FinanceCashFlow, FinanceMonth, FinanceWaiting, MoneyFlow, PaidNotCounted } from '@/lib/types';

import { ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { useAddressMonth } from './address';
import { CsvButton } from './CsvButton';
import { Amount, AskedAmount, Currencies, LineTable, SourcesDialog, WithoutNet, type AskedFigure } from './Figures';
import { costsHref, linkClass } from './links';
import { MONTHS_PATH, MonthSelect } from './MonthSelect';

const totalsOf = (flow: MoneyFlow) => [
  { label: 'Masuk', amount: flow.money_in, previous: flow.previous_in },
  { label: 'Keluar', amount: flow.money_out, previous: flow.previous_out },
  { label: 'Selisih', amount: flow.net, previous: flow.previous_net },
];

function Total({ flow, everyUnit }: { flow: MoneyFlow; everyUnit: boolean }) {
  return (
    <Panel title={everyUnit ? 'Semua unit bersama' : 'Unit yang bisa Anda lihat'} titleId="cash-flow-total">
      <dl className="grid gap-3 sm:grid-cols-3" data-testid="cash-flow-total">
        {totalsOf(flow).map((total) => (
          <div key={total.label} className="rounded-lg border border-white/10 px-3 py-2">
            <dt className="text-xs text-slate-400">{total.label}</dt>
            <dd className="text-lg">
              <Amount value={total.amount} strong />
            </dd>
            <dd className="text-xs text-slate-500">{`Bulan sebelumnya ${formatRupiah(total.previous)}`}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

/** Costs somebody says were paid and that are no cost, or not yet: the money left, so the page says so. */
function NotCounted({ of, unit }: { of: PaidNotCounted; unit: string }) {
  const paid = (part: FinanceWaiting) => `${part.count} biaya, ${formatRupiah(part.amount)}, sudah dibayar tetapi`;
  return (
    <>
      {of.waiting.count > 0 ? (
        <p className="mt-2 text-sm text-amber-200" data-testid="cash-flow-waiting">
          {`${paid(of.waiting)} menunggu persetujuan, jadi belum dihitung. `}
          <Link href={costsHref({ unit, view: 'WAITING' })} className={linkClass}>
            Lihat yang menunggu
          </Link>
        </p>
      ) : null}
      {of.declined.count > 0 ? <p className="mt-2 text-sm text-amber-200" data-testid="cash-flow-declined">{`${paid(of.declined)} ditolak, jadi tidak dihitung.`}</p> : null}
    </>
  );
}

/** Rupiah that really came in and went out (docs/phase-9/DESIGN.md section 3): the one figure added up over the units. */
export function CashFlow() {
  const me = useMe();
  const readable = hasAnyBu(me, PERMISSIONS.financeRead);
  const [month, setMonth] = useAddressMonth();
  const [asked, setAsked] = useState<AskedFigure | null>(null);
  const months = useApiResource<{ items: FinanceMonth[] }>(readable ? MONTHS_PATH : null);
  const page = useApiResource<FinanceCashFlow>(readable ? '/api/v1/finance/cash-flow' : null, { month });

  if (!readable) {
    return (
      <>
        <PageHeader title="Arus kas" />
        <Forbidden message="Arus kas terbuka bagi Owner, Finance, dan Auditor." />
      </>
    );
  }
  const data = page.data;
  return (
    <div className="space-y-6">
      <PageHeader
        title="Arus kas"
        description="Uang rupiah yang benar-benar masuk dan keluar dalam satu bulan. Uang yang Anda setor ke laci atau ambil dari laci tidak dihitung: itu tetap uang usaha."
        actions={
          <div className="flex flex-wrap items-end gap-3">
            <MonthSelect id="cash-flow-month" months={months.data?.items} value={month} onChange={setMonth} />
            <CsvButton path="/api/v1/finance/cash-flow.csv" query={{ month }} fallbackName={`arus-kas-${month}.csv`} />
          </div>
        }
      />
      {page.error ? <ErrorBanner message={describeFinanceError(page.error)} /> : null}
      {page.loading ? <LoadingState label="Menghitung arus kas…" /> : null}
      {data ? (
        <>
          {data.running ? <p className="text-sm text-amber-200">{`${formatMonth(month)} belum selesai.`}</p> : null}
          <Total flow={data.total} everyUnit={data.every_unit} />
          {data.units.map((unit) => (
            <Panel key={unit.business_unit_id} title={visibleText(unit.name)} titleId={`cash-flow-${unit.business_unit_id}`} data-testid="cash-flow-unit" data-unit={unit.code}>
              <LineTable caption={`Arus kas ${visibleText(unit.name)}`} lines={unit.lines} month={month} unitId={unit.business_unit_id} totals={totalsOf(unit)} onAsk={setAsked} />
              <NotCounted of={unit} unit={unit.business_unit_id} />
            </Panel>
          ))}
          {data.company ? (
            <Panel title="Biaya bersama yang dibayar" titleId="cash-flow-company" data-testid="cash-flow-company">
              <p className="text-sm text-slate-300">
                <AskedAmount figure={{ line: 'COSTS_PAID', title: 'Biaya bersama yang dibayar', month, unitId: null }} amount={data.company.amount} open={data.company.sources && data.company.amount !== '0'} onAsk={setAsked} />
                {`. Bulan sebelumnya ${formatRupiah(data.company.previous)}. Sudah termasuk dalam jumlah di atas.`}
              </p>
              <NotCounted of={data.company} unit="company" />
            </Panel>
          ) : null}
          {data.royalties_left_out.length + data.royalties_without_net.length > 0 ? (
            <Panel title="Belum termasuk: royalti" titleId="cash-flow-royalties">
              <Currencies rows={data.royalties_left_out} what="Royalti menurut laporan bulan ini" />
              <WithoutNet rows={data.royalties_without_net} />
              <p className="mt-1 text-xs text-slate-400">Aplikasi tahu isi laporannya, tetapi tidak tahu kapan uangnya masuk ke rekening. Karena itu tidak dijumlahkan.</p>
            </Panel>
          ) : null}
        </>
      ) : null}
      {asked ? <SourcesDialog figure={asked} onClose={() => setAsked(null)} /> : null}
    </div>
  );
}
