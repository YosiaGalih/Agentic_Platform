'use client';

import Link from 'next/link';
import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import {
  CANCEL_STOCK_LABELS,
  describeKopiError,
  formatValue,
  labelOf,
  ORDER_STATUS_LABELS,
  ORDER_STATUS_TONES,
  orderLineLabel,
  PAYMENT_METHOD_LABELS,
  PAYMENT_RECORD_LABELS,
  PAYMENT_STATUS_LABELS,
  PAYMENT_STATUS_TONES,
  stockWarningText,
} from '@/lib/kopiFormat';
import { canKopi, isGlobalOwner, PERMISSIONS } from '@/lib/permissions';
import { isUuid, visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiChannel, KopiOrder, KopiPayment, KopiRefund } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { CancelOrderDialog } from './CancelOrderDialog';
import { DiscountApprovalDialog } from './DiscountApprovalDialog';
import { kopiFieldText, TextField } from './fields';
import { OrderTotals } from './OrderTotals';
import { PaymentBar } from './PaymentBar';
import { RefundDialog } from './RefundDialog';
import { RefundTable } from './RefundList';

const OPEN_STATUSES = new Set(['DRAFT', 'MENUNGGU_DISKON', 'DIKONFIRMASI']);
const DRAFT_STATUSES = new Set(['DRAFT', 'MENUNGGU_DISKON']);
const PAYABLE_STATUSES = new Set(['DIKONFIRMASI', 'SELESAI']);

/** A recorded payment taken back, with its reason (kopi.orders.manage); refunds that hold the money come first. */
function PaymentRow({ payment, canReverse, onReversed }: { payment: KopiPayment; canReverse: boolean; onReversed: (order: KopiOrder) => void }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const reasonId = useId();
  const label = `${labelOf(PAYMENT_METHOD_LABELS, payment.method)} ${formatValue(payment.amount)}`;

  async function reverse() {
    setBusy(true);
    setError(undefined);
    try {
      onReversed(await api.post<KopiOrder>(`/api/v1/kopi/payments/${payment.id}/reverse`, { reason }));
      setOpen(false);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 py-2 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-white">{label}</span>
        {payment.reference ? <span className="text-slate-400">{`Ref. ${visibleText(payment.reference)}`}</span> : null}
        <Chip tone={payment.status === 'TERCATAT' ? 'success' : 'neutral'}>{PAYMENT_RECORD_LABELS[payment.status]}</Chip>
        <span className="text-xs text-slate-400">{formatDateTime(payment.recorded_at)}</span>
        {payment.status === 'TERCATAT' && canReverse && !open ? (
          <button type="button" className={buttonClass.ghost} aria-label={`Balik pembayaran ${label}`} onClick={() => setOpen(true)}>
            Balik
          </button>
        ) : null}
      </div>
      {payment.reverse_reason ? <p className="text-slate-400">{`Dibalik karena: ${visibleText(payment.reverse_reason)}`}</p> : null}
      {open ? (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void reverse();
          }}
        >
          <div className="min-w-56 flex-1">
            <TextField id={reasonId} label="Alasan pembalikan" value={reason} onChange={setReason} maxLength={200} required error={kopiFieldText(error, 'reason')} />
          </div>
          <button type="submit" className={buttonClass.danger} disabled={busy || reason.trim() === ''}>
            Balik pembayaran
          </button>
          <button type="button" className={buttonClass.ghost} disabled={busy} onClick={() => setOpen(false)}>
            Kembali
          </button>
        </form>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
    </li>
  );
}

/**
 * One order as the API computed it: its lines (HPP only for holders of kopi.costs.read, as the API sends it),
 * totals, discount decision, payments and refunds, with the actions each role may take (DESIGN sections 5 and 7).
 */
export function OrderDetail({ orderId }: { orderId: string }) {
  const me = useMe();
  const valid = isUuid(orderId);
  const loaded = useApiResource<KopiOrder>(valid ? `/api/v1/kopi/orders/${orderId}` : null);
  const [changed, setChanged] = useState<KopiOrder | null>(null);
  const order = changed ?? loaded.data ?? null;
  const unit = order?.business_unit_id;
  const channels = useApiResource<{ items: KopiChannel[] }>(unit ? '/api/v1/kopi/channels' : null, { business_unit_id: unit });
  const refunds = useApiResource<{ refunds: KopiRefund[] }>(valid && order && order.money.received !== '0' ? `/api/v1/kopi/orders/${orderId}/refunds` : null);
  const [dialog, setDialog] = useState<'cancel' | 'discount' | 'refund' | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  if (!valid) return <EmptyState>Pesanan tidak ditemukan.</EmptyState>;
  if (loaded.error && !changed) return <ErrorBanner message={describeKopiError(loaded.error)} />;
  if (!order) return <LoadingState />;

  const channel = channels.data?.items.find((entry) => entry.id === order.channel_id);
  const manage = canKopi(me, PERMISSIONS.kopiOrdersManage, order.business_unit_id);
  const showHpp = canKopi(me, PERMISSIONS.kopiCostsRead, order.business_unit_id);
  const approver = canKopi(me, PERMISSIONS.kopiDiscountsApprove, order.business_unit_id) && (me?.user.id !== order.created_by || isGlobalOwner(me));
  const decision = order.discount_decision?.decision ?? null;
  const hasPayments = order.payments.some((payment) => payment.status === 'TERCATAT');
  const mayRefund = canKopi(me, PERMISSIONS.kopiRefundsRequest, order.business_unit_id) && hasPayments && order.money.refundable !== '0';
  const mayCancel = manage && OPEN_STATUSES.has(order.status) && order.money.received === '0';
  const payable = manage && PAYABLE_STATUSES.has(order.status) && order.money.remaining !== null && order.money.remaining !== '0';

  function update(next: KopiOrder, message: string | null = null) {
    setChanged(next);
    setDialog(null);
    setNotice(message);
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={order.number ?? 'Draf pesanan'}
        description={`Hari usaha ${order.business_date}${channel ? ` · ${visibleText(channel.name)}` : ''}${order.customer_name ? ` · ${visibleText(order.customer_name)}` : ''}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={ORDER_STATUS_TONES[order.status]}>{ORDER_STATUS_LABELS[order.status]}</Chip>
            {PAYABLE_STATUSES.has(order.status) ? <Chip tone={PAYMENT_STATUS_TONES[order.money.status]}>{PAYMENT_STATUS_LABELS[order.money.status]}</Chip> : null}
            {order.pay_later ? <Chip tone="warning">Bayar nanti</Chip> : null}
            {manage && OPEN_STATUSES.has(order.status) ? (
              <Link href={`/kopi/kasir?order=${order.id}`} className={buttonClass.secondary}>
                Buka di kasir
              </Link>
            ) : null}
          </div>
        }
      />
      {notice ? <SuccessBanner message={notice} /> : null}

      <Panel title="Isi pesanan">
        <div className="space-y-4">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Produk</th>
                  <th className="py-2 pr-3 text-right">Harga</th>
                  <th className="py-2 pr-3 text-right">Total baris</th>
                  <th className="py-2 pr-3 text-right">Neto</th>
                  {showHpp ? <th className="py-2 text-right">HPP</th> : null}
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {order.lines.map((line) => (
                  <tr key={line.id ?? line.line_no}>
                    <td className="py-2 pr-3 text-white">{orderLineLabel(line)}</td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{formatValue(line.unit_price)}</td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{formatValue(line.line_total)}</td>
                    <td className="py-2 pr-3 text-right tabular-nums text-white">{formatValue(line.line_net)}</td>
                    {showHpp ? <td className="py-2 text-right tabular-nums text-slate-300">{formatValue(line.hpp_total)}</td> : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {order.totals ? <OrderTotals totals={order.totals} /> : null}
          {order.stock_warnings.length > 0 && OPEN_STATUSES.has(order.status) ? (
            <ul className="space-y-1 text-sm text-amber-200">
              {order.stock_warnings.map((warning) => (
                <li key={warning.item_id}>{stockWarningText(warning)}</li>
              ))}
            </ul>
          ) : null}
          {order.note ? <p className="text-sm text-slate-300">{`Catatan: ${visibleText(order.note)}`}</p> : null}
          {order.status === 'DIBATALKAN' ? (
            <p className="text-sm text-slate-300">
              {`Alasan pembatalan: ${visibleText(order.cancel_reason ?? '')}${order.cancel_stock ? ` · ${CANCEL_STOCK_LABELS[order.cancel_stock]}` : ''}`}
            </p>
          ) : null}
        </div>
      </Panel>

      {/* The API says whether the order as it stands needs the Owner: a saved draft can come to need one, and a
          waiting order can stop needing one, when a price, a promo or the policy changes. */}
      {DRAFT_STATUSES.has(order.status) && order.needs_discount_approval ? (
        <Panel title="Persetujuan diskon">
          <div className="flex flex-wrap items-center gap-3 text-sm">
            {decision === 'APPROVED' ? (
              <span className="text-emerald-200">Diskon disetujui Owner.</span>
            ) : decision === 'REJECTED' ? (
              <span className="text-rose-200">{`Diskon ditolak Owner${order.discount_decision?.reason ? `: ${visibleText(order.discount_decision.reason)}` : ''}.`}</span>
            ) : (
              <span className="text-amber-200">Menunggu persetujuan diskon Owner</span>
            )}
            {order.discount_decision?.own_request ? <Chip tone="violet">Diputuskan sendiri oleh Owner</Chip> : null}
            {decision === null && approver && order.payload_hash ? (
              <button type="button" className={buttonClass.primary} onClick={() => setDialog('discount')}>
                Putuskan diskon
              </button>
            ) : null}
          </div>
        </Panel>
      ) : null}

      {PAYABLE_STATUSES.has(order.status) ? (
        <Panel title="Pembayaran">
          <div className="space-y-3">
            {order.payments.length === 0 ? (
              <EmptyState>Belum ada pembayaran.</EmptyState>
            ) : (
              <ul className="divide-y divide-white/5">
                {order.payments.map((payment) => (
                  <PaymentRow key={payment.id} payment={payment} canReverse={manage} onReversed={(next) => update(next, 'Pembayaran dibalik.')} />
                ))}
              </ul>
            )}
            {payable ? <PaymentBar order={order} channelKind={channel?.kind} onRecorded={(next) => update(next, 'Pembayaran dicatat.')} /> : null}
          </div>
        </Panel>
      ) : null}

      {order.money.received !== '0' || (refunds.data?.refunds.length ?? 0) > 0 ? (
        <Panel
          title="Refund"
          actions={
            mayRefund ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setDialog('refund')}>
                Minta refund
              </button>
            ) : null
          }
        >
          {refunds.data ? (
            <RefundTable
              refunds={refunds.data.refunds}
              showOrder={false}
              onChanged={() => {
                // A refund paid out changes what the order holds: the API recomputes it.
                refunds.reload();
                loaded.reload();
                setChanged(null);
              }}
            />
          ) : refunds.error ? (
            <ErrorBanner message={describeKopiError(refunds.error)} />
          ) : (
            <LoadingState />
          )}
        </Panel>
      ) : null}

      {mayCancel ? (
        <div className="flex justify-end">
          <button type="button" className={buttonClass.danger} onClick={() => setDialog('cancel')}>
            Batalkan pesanan
          </button>
        </div>
      ) : null}

      {dialog === 'cancel' ? <CancelOrderDialog order={order} onClose={() => setDialog(null)} onCancelled={(next) => update(next, 'Pesanan dibatalkan.')} /> : null}
      {dialog === 'discount' ? <DiscountApprovalDialog order={order} onClose={() => setDialog(null)} onDecided={(next) => update(next)} /> : null}
      {dialog === 'refund' ? (
        <RefundDialog
          order={order}
          channelKind={channel?.kind}
          onClose={() => setDialog(null)}
          onRequested={() => {
            setDialog(null);
            setNotice('Refund diminta; menunggu persetujuan Owner.');
            refunds.reload();
          }}
        />
      ) : null}
    </div>
  );
}
