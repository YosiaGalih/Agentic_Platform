'use client';

import Link from 'next/link';

import { AGE_BUCKET_LABELS, AGE_BUCKETS, formatDate, formatRupiah } from '@/lib/clientFormat';
import { describeFinanceError } from '@/lib/financeFormat';
import { useApiResource } from '@/lib/hooks';
import { hasAnyBu, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { FinanceReceivables } from '@/lib/types';

import { EmptyState, ErrorBanner, Forbidden, LoadingState, PageHeader, Panel } from '../ui';
import { CsvButton } from './CsvButton';

const NAMES_ELSEWHERE = 'Nama dan nomornya hanya untuk yang boleh membukanya di halaman unitnya.';
const row = 'flex items-start justify-between gap-3 py-2';

function Clients({ clients }: { clients: NonNullable<FinanceReceivables['clients']> }) {
  return (
    <Panel title="Klien" titleId="receivables-clients" data-testid="receivables-clients">
      <div className="space-y-3">
        <dl className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {[...AGE_BUCKETS.map((bucket) => [bucket, AGE_BUCKET_LABELS[bucket]] as const), ['ALL', 'Jumlah'] as const].map(([key, label]) => (
            <div key={key} className="rounded-lg border border-white/10 px-3 py-2">
              <dt className="text-xs text-slate-400">{label}</dt>
              <dd className="text-sm font-medium tabular-nums text-slate-100">{formatRupiah(clients.totals[key] ?? '0')}</dd>
            </div>
          ))}
        </dl>
        {clients.rows === null ? <p className="text-xs text-slate-400">{NAMES_ELSEWHERE}</p> : null}
        {clients.rows?.length === 0 ? <EmptyState>Tidak ada invoice yang belum lunas.</EmptyState> : null}
        <ul className="divide-y divide-white/5 text-sm">
          {clients.rows?.map((invoice) => (
            <li key={invoice.invoice_id} className={row} data-testid="receivable">
              <span className="min-w-0">
                <span className="block break-words text-slate-100">{visibleText(invoice.client_name)}</span>
                <span className="block text-xs text-slate-400">
                  {`${visibleText(invoice.number)} · jatuh tempo ${formatDate(invoice.due_on)}${invoice.days_overdue > 0 ? `, lewat ${invoice.days_overdue} hari` : ''}`}
                </span>
              </span>
              <span className="whitespace-nowrap tabular-nums text-slate-100">{formatRupiah(invoice.outstanding)}</span>
            </li>
          ))}
        </ul>
      </div>
    </Panel>
  );
}

function Guests({ kopi }: { kopi: NonNullable<FinanceReceivables['kopi']> }) {
  return (
    <Panel title="Kopi: bayar nanti" titleId="receivables-kopi" data-testid="receivables-kopi">
      <div className="space-y-3">
        <p className="text-sm text-slate-300">{kopi.orders === 0 ? 'Semua pesanan sudah lunas.' : `${kopi.orders} pesanan belum lunas, sisanya ${formatRupiah(kopi.amount)}.`}</p>
        {kopi.rows === null && kopi.orders > 0 ? <p className="text-xs text-slate-400">{NAMES_ELSEWHERE}</p> : null}
        <ul className="divide-y divide-white/5 text-sm">
          {kopi.rows?.map((order) => (
            <li key={order.order_id} className={row} data-testid="receivable">
              <span className="min-w-0">
                <Link href={`/kopi/orders/${order.order_id}`} className="block break-words text-violet-300 hover:underline">
                  {order.number === null ? 'Pesanan tanpa nomor' : visibleText(order.number)}
                </Link>
                <span className="block break-words text-xs text-slate-400">{`${formatDate(order.business_date)} · ${order.customer_name === null ? 'tanpa nama' : visibleText(order.customer_name)}`}</span>
              </span>
              <span className="text-right">
                <span className="block whitespace-nowrap tabular-nums text-slate-100">{formatRupiah(order.outstanding)}</span>
                {order.outstanding === order.total ? null : <span className="block whitespace-nowrap text-xs text-slate-500">{`dari ${formatRupiah(order.total)}`}</span>}
              </span>
            </li>
          ))}
        </ul>
        {kopi.truncated ? <p className="text-xs text-slate-500">Hanya 200 pesanan terlama yang tampil; jumlahnya tetap menghitung semuanya.</p> : null}
      </div>
    </Panel>
  );
}

/** What clients and guests of the shop still owe today. */
export function Receivables() {
  const me = useMe();
  const readable = hasAnyBu(me, PERMISSIONS.financeRead);
  const page = useApiResource<FinanceReceivables>(readable ? '/api/v1/finance/receivables' : null);

  if (!readable) {
    return (
      <>
        <PageHeader title="Piutang" />
        <Forbidden message="Piutang terbuka bagi Owner, Finance, dan Auditor." />
      </>
    );
  }
  const data = page.data;
  return (
    <div className="space-y-6">
      <PageHeader
        title="Piutang"
        description="Uang yang masih harus dibayar orang kepada usaha Anda, per hari ini."
        actions={<CsvButton path="/api/v1/finance/receivables.csv" fallbackName="piutang.csv" />}
      />
      {page.error ? <ErrorBanner message={describeFinanceError(page.error)} /> : null}
      {page.loading ? <LoadingState label="Memuat piutang…" /> : null}
      {data ? (
        <>
          <p className="text-lg text-slate-200" data-testid="receivables-amount">
            Seluruhnya <strong className="text-white">{formatRupiah(data.amount)}</strong>
          </p>
          {data.clients ? <Clients clients={data.clients} /> : null}
          {data.kopi ? <Guests kopi={data.kopi} /> : null}
          {!data.clients && !data.kopi ? <EmptyState>Unit Anda tidak punya piutang.</EmptyState> : null}
        </>
      ) : null}
    </div>
  );
}
