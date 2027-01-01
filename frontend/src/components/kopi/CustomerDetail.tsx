'use client';

import Link from 'next/link';
import { useState } from 'react';

import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatValue, ORDER_STATUS_LABELS, ORDER_STATUS_TONES, PAYMENT_STATUS_LABELS, PAYMENT_STATUS_TONES } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiCustomer, KopiCustomerDetail, KopiOrderStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel } from '../ui';
import { CustomerForm } from './CustomerForm';

const PAID_STATUSES = new Set<KopiOrderStatus>(['DIKONFIRMASI', 'SELESAI']);

/** A customer: how to reach them (for those who may read it), what they still owe and their latest orders. */
export function CustomerDetail({ customerId }: { customerId: string }) {
  const me = useMe();
  const known = isUuid(customerId);
  const path = `/api/v1/kopi/customers/${customerId}`;
  const customer = useApiResource<KopiCustomerDetail>(known ? path : null);
  const [asking, setAsking] = useState(false);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);

  if (!known) {
    return <ErrorBanner message="Data tidak ditemukan." />;
  }
  if (customer.error) {
    return <ErrorBanner message={describeKopiError(customer.error)} />;
  }
  if (!customer.data) {
    return <LoadingState />;
  }
  const data = customer.data;
  const active = data.status === 'ACTIVE';
  const canManage = canKopi(me, PERMISSIONS.kopiOrdersManage, data.business_unit_id);
  const seesPhone = canKopi(me, PERMISSIONS.kopiCustomersRead, data.business_unit_id);

  async function archive() {
    setBusy(true);
    setError(undefined);
    try {
      await api.post<KopiCustomer>(`${path}/archive`);
      setAsking(false);
      customer.reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <Link href="/kopi/customers" className="text-sm text-violet-300 hover:text-violet-200">
        ← Semua pelanggan
      </Link>
      <PageHeader
        title={visibleText(data.name)}
        description={`Dicatat ${formatDateTime(data.created_at)}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={active ? 'success' : 'neutral'}>{active ? 'Aktif' : data.erased ? 'Dihapus' : 'Diarsipkan'}</Chip>
            {canManage && !data.erased && !asking && !editing ? (
              <>
                <button type="button" className={buttonClass.ghost} onClick={() => setEditing(true)}>
                  Ubah
                </button>
                {active ? (
                  <button type="button" className={buttonClass.ghost} onClick={() => setAsking(true)}>
                    Arsipkan
                  </button>
                ) : null}
              </>
            ) : null}
          </div>
        }
      />
      {editing ? (
        <Panel title="Perbaiki data pelanggan">
          <CustomerForm
            businessUnitId={data.business_unit_id}
            customer={data}
            withPhone={seesPhone}
            onSaved={() => {
              setEditing(false);
              customer.reload();
            }}
            onCancel={() => setEditing(false)}
          />
        </Panel>
      ) : null}
      {asking ? (
        <Panel title="Arsipkan pelanggan ini?">
          <p className="text-sm text-slate-200">
            {data.unpaid_orders > 0
              ? `Pelanggan ini masih punya ${data.unpaid_orders} pesanan yang belum lunas. Tagihannya tetap ada, tetapi namanya tidak lagi muncul saat memilih pelanggan.`
              : 'Namanya tidak lagi muncul saat memilih pelanggan. Pesanan lamanya tetap ada. Ini tidak bisa dibatalkan.'}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className={buttonClass.danger} disabled={busy} onClick={() => void archive()}>
              Ya, arsipkan
            </button>
            <button type="button" className={buttonClass.ghost} onClick={() => setAsking(false)}>
              Batal
            </button>
          </div>
        </Panel>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <Panel>
        <dl className="grid gap-4 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-slate-400">Belum dibayar</dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums text-white" data-testid="kopi-customer-owed">
              {data.unpaid_orders > 0 ? `${formatValue(data.owed)} · ${data.unpaid_orders} pesanan` : 'Tidak ada'}
            </dd>
            <dd className="mt-1 text-xs text-slate-400">Pesanan langsung yang sudah diserahkan dan belum lunas.</dd>
          </div>
          {seesPhone ? (
            <div>
              <dt className="text-slate-400">Telepon</dt>
              <dd className="mt-1 text-white">{data.phone ? visibleText(data.phone) : 'Tidak dicatat'}</dd>
            </div>
          ) : null}
        </dl>
      </Panel>
      <Panel title="Pesanan">
        {data.orders.length === 0 ? (
          <EmptyState>Belum ada pesanan atas nama ini.</EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Nomor</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Kanal</th>
                  <th className="py-2 pr-3 text-right">Total</th>
                  <th className="py-2 pr-3 text-right">Sisa</th>
                  <th className="py-2 pr-3">Bayar</th>
                  <th className="py-2">Dibuat</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {data.orders.map((order) => (
                  <tr key={order.id} data-testid="kopi-customer-order">
                    <td className="py-2 pr-3">
                      <Link href={`/kopi/orders/${order.id}`} className="whitespace-nowrap font-medium text-violet-300 hover:text-violet-200">
                        {order.number ?? 'Draf'}
                      </Link>
                    </td>
                    <td className="py-2 pr-3">
                      <Chip tone={ORDER_STATUS_TONES[order.status]}>{ORDER_STATUS_LABELS[order.status]}</Chip>
                    </td>
                    <td className="py-2 pr-3 text-slate-300">{visibleText(order.channel_name)}</td>
                    <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums text-white">{formatValue(order.total)}</td>
                    <td className="whitespace-nowrap py-2 pr-3 text-right tabular-nums text-slate-300">{formatValue(order.remaining)}</td>
                    <td className="py-2 pr-3">
                      {PAID_STATUSES.has(order.status) ? (
                        order.remaining === null ? (
                          <span className="text-xs text-slate-400">Lewat platform</span>
                        ) : (
                          <Chip tone={PAYMENT_STATUS_TONES[order.payment_status]}>{PAYMENT_STATUS_LABELS[order.payment_status]}</Chip>
                        )
                      ) : null}
                    </td>
                    <td className="whitespace-nowrap py-2 text-slate-400">{formatDateTime(order.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data.more_orders ? <p className="mt-3 text-xs text-slate-400">Hanya 50 pesanan terbaru yang ditampilkan.</p> : null}
      </Panel>
    </div>
  );
}
