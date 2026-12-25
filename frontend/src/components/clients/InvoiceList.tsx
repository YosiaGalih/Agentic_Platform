'use client';

import { useId, useMemo, useState } from 'react';

import { describeClientError, INVOICE_STATE_LABELS } from '@/lib/clientFormat';
import { recordedText } from '@/lib/clientMoney';
import { usePaginatedList } from '@/lib/hooks';
import { canRecordPayments, canVoidInvoices, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { ClientInvoice, InvoiceState } from '@/lib/types';

import { buttonClass, EmptyState, ErrorBanner, Forbidden, inputClass, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { ClientUnitSelect, useClientUnit } from './ClientUnit';
import { InvoiceRows } from './InvoiceRows';
import { ReasonDialog } from './ReasonDialog';
import { RecordPaymentDialog } from './RecordPaymentForm';
import { useAddressItem } from './useAddressItem';

const STATES: readonly InvoiceState[] = ['ISSUED', 'VOID', 'CLOSED'];
export const INVOICES_PATH = '/api/v1/client-invoices';

/** The void dialog of one invoice: a reason, and a step-up the API asks for (the address brings it back). */
export function VoidInvoiceDialog({ invoice, onCancel, onDone }: { invoice: ClientInvoice; onCancel: () => void; onDone: (invoice: ClientInvoice) => void }) {
  return (
    <ReasonDialog<ClientInvoice>
      title={`Void invoice ${visibleText(invoice.number)}`}
      testId="void-invoice-dialog"
      path={`${INVOICES_PATH}/${invoice.id}/void`}
      confirmLabel="Void invoice"
      onCancel={onCancel}
      onDone={onDone}
    >
      <p className="text-sm text-slate-300">
        Invoice yang di-void tetap tercatat dengan nomornya (nomor tidak dipakai ulang) dan tidak bisa dibayar lagi. Hanya invoice tanpa
        pembayaran yang bisa di-void. Tindakan ini meminta verifikasi ulang (MFA).
      </p>
    </ReasonDialog>
  );
}

/**
 * The invoices of a CLIENT_SERVICES unit, newest first (DESIGN section 12), for readers of
 * clients.invoices.read; whoever may record payments records one from its row, and the outcome shown is the
 * API's (what the payment paid off, waiting for Finance).
 */
export function InvoiceList() {
  const me = useMe();
  const { units, unitId, setUnitId } = useClientUnit(PERMISSIONS.clientsInvoicesRead);
  const [stateFilter, setStateFilter] = useState<InvoiceState | ''>('');
  const [recording, setRecording] = useState<ClientInvoice | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const selectId = useId();
  const stateId = useId();
  const query = useMemo(() => ({ business_unit_id: unitId ?? undefined, state: stateFilter || undefined, limit: 50 }), [unitId, stateFilter]);
  const list = usePaginatedList<ClientInvoice>(unitId ? INVOICES_PATH : null, query);
  const voiding = useAddressItem<ClientInvoice>('void', list.items, list.loading, (id) => `${INVOICES_PATH}/${id}`);

  if (!unitId) {
    return <Forbidden message="Invoice terbuka bagi Sales, Finance dan Owner di unit layanan video klien." />;
  }
  const mayVoid = canVoidInvoices(me, unitId);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Invoice"
        description="Invoice DP, pelunasan dan tambahan; jumlah, pembayaran dan sisa tagihan dihitung server."
        actions={<ClientUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      {message ? <SuccessBanner message={message} /> : null}
      <Panel
        actions={
          <div>
            <label htmlFor={stateId} className="sr-only">
              Status invoice
            </label>
            <select id={stateId} className={`${inputClass} w-56`} value={stateFilter} onChange={(event) => setStateFilter(event.target.value as InvoiceState | '')}>
              <option value="">Semua status</option>
              {STATES.map((state) => (
                <option key={state} value={state}>
                  {INVOICE_STATE_LABELS[state]}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {list.error ? <ErrorBanner message={describeClientError(list.error)} /> : null}
        {list.loading ? <LoadingState label="Memuat invoice…" /> : null}
        {!list.loading && !list.error && list.items.length === 0 ? <EmptyState>Belum ada invoice.</EmptyState> : null}
        <InvoiceRows
          invoices={list.items}
          mayRecord={canRecordPayments(me, unitId)}
          mayVoid={mayVoid}
          onRecord={(invoice) => {
            setMessage(null);
            setRecording(invoice);
          }}
          onVoid={(invoice) => {
            setMessage(null);
            voiding.open(invoice);
          }}
        />
        {list.nextCursor ? (
          <div className="mt-3 flex justify-center">
            <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
              {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
            </button>
          </div>
        ) : null}
      </Panel>
      {recording ? (
        <RecordPaymentDialog
          invoice={recording}
          onCancel={() => setRecording(null)}
          onRecorded={(payment) => {
            setRecording(null);
            setMessage(recordedText(payment));
            list.reload();
          }}
        />
      ) : null}
      {voiding.item && mayVoid ? (
        <VoidInvoiceDialog
          invoice={voiding.item}
          onCancel={() => voiding.open(null)}
          onDone={(invoice) => {
            voiding.open(null);
            setMessage(`Invoice ${visibleText(invoice.number)} di-void.`);
            list.reload();
          }}
        />
      ) : null}
    </div>
  );
}
