'use client';

import Link from 'next/link';
import { useId, useState } from 'react';

import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatValue, ORDER_STATUS_LABELS, ORDER_STATUS_TONES, PAYMENT_STATUS_LABELS, PAYMENT_STATUS_TONES } from '@/lib/kopiFormat';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { KopiChannel, KopiOrderStatus, KopiOrderSummary } from '@/lib/types';

import { Chip, EmptyState, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel } from '../ui';
import { SelectField } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

const STATUS_FILTERS: { value: '' | KopiOrderStatus; label: string }[] = [
  { value: '', label: 'Semua' },
  ...(Object.keys(ORDER_STATUS_LABELS) as KopiOrderStatus[]).map((status) => ({ value: status, label: ORDER_STATUS_LABELS[status] })),
];

const PAID_STATUSES = new Set<KopiOrderStatus>(['DIKONFIRMASI', 'SELESAI']);

/**
 * The orders of one business day (today by default, in Jakarta time), newest first. Totals and payment status are
 * the API's; a draft has no number yet.
 */
export function OrderList() {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiOrdersRead);
  const [status, setStatus] = useState<'' | KopiOrderStatus>('');
  const [day, setDay] = useState('');
  const ids = { unit: useId(), status: useId(), day: useId() };
  const orders = useApiResource<{ items: KopiOrderSummary[] }>(unitId ? '/api/v1/kopi/orders' : null, {
    business_unit_id: unitId ?? undefined,
    business_date: day || undefined,
    status: status || undefined,
  });
  const channels = useApiResource<{ items: KopiChannel[] }>(unitId ? '/api/v1/kopi/channels' : null, { business_unit_id: unitId ?? undefined });
  if (!unitId) {
    return <Forbidden message="Pesanan terbuka bagi peran yang membaca pesanan KOPI BUKA TUTUP." />;
  }
  const channelName = (id: string) => channels.data?.items.find((channel) => channel.id === id)?.name ?? '';

  return (
    <div className="space-y-4">
      <PageHeader
        title="Pesanan"
        description="Pesanan per hari usaha (zona Jakarta). Total dan status bayar dihitung server."
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <KopiUnitSelect id={ids.unit} units={units} unitId={unitId} onChange={setUnitId} />
            <div>
              <label htmlFor={ids.day} className={labelClass}>
                Hari usaha
              </label>
              <input id={ids.day} type="date" className={inputClass} value={day} onChange={(event) => setDay(event.target.value)} />
            </div>
            <SelectField id={ids.status} label="Status" value={status} onChange={setStatus} options={STATUS_FILTERS} />
          </div>
        }
      />
      <Panel>
        {orders.error ? (
          <ErrorBanner message={describeKopiError(orders.error)} />
        ) : !orders.data ? (
          <LoadingState />
        ) : orders.data.items.length === 0 ? (
          <EmptyState>Belum ada pesanan pada hari ini.</EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Nomor</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Kanal</th>
                  <th className="py-2 pr-3 text-right">Total</th>
                  <th className="py-2 pr-3">Bayar</th>
                  <th className="py-2">Dibuat</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {orders.data.items.map((order) => (
                  <tr key={order.id} data-testid="kopi-order-row">
                    <td className="py-2 pr-3">
                      <Link href={`/kopi/orders/${order.id}`} className="font-medium text-violet-300 hover:text-violet-200">
                        {order.number ?? 'Draf'}
                      </Link>
                    </td>
                    <td className="py-2 pr-3">
                      <Chip tone={ORDER_STATUS_TONES[order.status]}>{ORDER_STATUS_LABELS[order.status]}</Chip>
                    </td>
                    <td className="py-2 pr-3 text-slate-300">{visibleText(channelName(order.channel_id))}</td>
                    <td className="py-2 pr-3 text-right tabular-nums text-white">{formatValue(order.total)}</td>
                    <td className="py-2 pr-3">
                      {PAID_STATUSES.has(order.status) ? <Chip tone={PAYMENT_STATUS_TONES[order.payment_status]}>{PAYMENT_STATUS_LABELS[order.payment_status]}</Chip> : null}
                    </td>
                    <td className="py-2 text-slate-400">{formatDateTime(order.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
