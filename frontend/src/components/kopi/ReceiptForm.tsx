'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { jakartaToday, parseRupiahInput } from '@/lib/clientFormat';
import { describeKopiError, formatQuantity, formatUnitCost, formatValue, kopiUnitLabel, PAYMENT_SOURCE_LABELS } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiEnteredIn, KopiItem, KopiPaymentSource, KopiReceipt, KopiReceiptInput, KopiReceiptPreview, KopiSupplier } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, localFieldError, optional, SelectField, TextField, useIntentKey } from './fields';

export const COST_JUMP_TEXT = 'Harga per satuan jauh berbeda dari biasanya — periksa jumlah dan total';
const SOURCES: readonly KopiPaymentSource[] = ['KAS_LACI', 'TRANSFER', 'LAINNYA'];
const MAX_LINES = 50;

interface Line {
  item_id: string;
  entered_in: KopiEnteredIn;
  quantity: string;
  total_cost: string;
}

const EMPTY_LINE: Line = { item_id: '', entered_in: 'BASE', quantity: '', total_cost: '' };

/**
 * Records goods received (DESIGN section 6, Review Focus 1). A typo here (1 KG typed as 1000 KG, a price per kilo
 * typed as the line total) would corrupt the moving average and every HPP for weeks, so recording takes three
 * steps: "Periksa" asks the API for each line's cost per base unit (flagged `cost_jump` when far from the
 * average), any edit drops that preview, and "Simpan" asks once more, naming each unit cost, before sending the
 * very body that was previewed with one Idempotency-Key per receipt.
 */
export function ReceiptForm({
  businessUnitId,
  items,
  suppliers,
  businessDate,
  onRecorded,
}: {
  businessUnitId: string;
  items: readonly KopiItem[];
  suppliers: readonly KopiSupplier[];
  businessDate?: string;
  onRecorded: (receipt: KopiReceipt) => void;
}) {
  const [lines, setLines] = useState<Line[]>([EMPTY_LINE]);
  const [supplierId, setSupplierId] = useState('');
  const [receivedOn, setReceivedOn] = useState(businessDate ?? jakartaToday());
  const [source, setSource] = useState<KopiPaymentSource>('KAS_LACI');
  const [note, setNote] = useState('');
  const [checked, setChecked] = useState<{ body: KopiReceiptInput; preview: KopiReceiptPreview } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [key, renewKey] = useIntentKey();
  const ids = { supplier: useId(), date: useId(), source: useId(), note: useId(), lines: useId() };
  const usable = items.filter((item) => item.status === 'ACTIVE' && item.kind !== 'PRODUK_JADI');
  const itemOf = (id: string) => items.find((item) => item.id === id);

  const changed = () => {
    setChecked(null);
    setConfirming(false);
  };
  const setLine = (index: number, change: Partial<Line>) => {
    setLines((current) => current.map((line, at) => (at === index ? { ...line, ...change } : line)));
    changed();
  };

  function body(): KopiReceiptInput | null {
    const out: KopiReceiptInput['lines'] = [];
    for (const [index, line] of lines.entries()) {
      const total = parseRupiahInput(line.total_cost);
      if (total === null || total === '') {
        setError(localFieldError(`lines.${index}.total_cost`, 'rupiah_format'));
        return null;
      }
      out.push({ item_id: line.item_id, entered_in: line.entered_in, quantity: line.quantity, total_cost: total });
    }
    return { business_unit_id: businessUnitId, supplier_id: supplierId || null, received_on: receivedOn, payment_source: source, note: optional(note), lines: out };
  }

  async function check() {
    setError(undefined);
    const request = body();
    if (!request) return;
    setBusy(true);
    try {
      setChecked({ body: request, preview: await api.post<KopiReceiptPreview>('/api/v1/kopi/receipts/preview', request) });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function record() {
    if (!checked) return;
    setBusy(true);
    setError(undefined);
    try {
      const receipt = await api.post<KopiReceipt>('/api/v1/kopi/receipts', checked.body, { idempotencyKey: key });
      renewKey();
      setLines([EMPTY_LINE]);
      setNote('');
      changed();
      onRecorded(receipt);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const unitText = (itemId: string) => {
    const item = itemOf(itemId);
    return item ? kopiUnitLabel(item.base_unit) : '';
  };
  const codeOf = (itemId: string) => visibleText(itemOf(itemId)?.code ?? itemId);

  return (
    <form
      className="space-y-4"
      data-testid="kopi-receipt-form"
      onSubmit={(event) => {
        event.preventDefault();
        void check();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-4">
        <div>
          <label htmlFor={ids.supplier} className={labelClass}>
            Pemasok (opsional)
          </label>
          <select
            id={ids.supplier}
            className={inputClass}
            value={supplierId}
            onChange={(event) => {
              setSupplierId(event.target.value);
              changed();
            }}
          >
            <option value="">Tanpa pemasok</option>
            {suppliers
              .filter((supplier) => supplier.status === 'ACTIVE')
              .map((supplier) => (
                <option key={supplier.id} value={supplier.id}>
                  {visibleText(supplier.name)}
                </option>
              ))}
          </select>
        </div>
        <TextField
          id={ids.date}
          label="Tanggal terima"
          type="date"
          value={receivedOn}
          onChange={(value) => {
            setReceivedOn(value);
            changed();
          }}
          error={kopiFieldText(error, 'received_on')}
        />
        <SelectField
          id={ids.source}
          label="Sumber uang"
          value={source}
          onChange={(value) => {
            setSource(value);
            changed();
          }}
          options={SOURCES.map((value) => ({ value, label: PAYMENT_SOURCE_LABELS[value] }))}
        />
        <TextField
          id={ids.note}
          label="Catatan (opsional)"
          value={note}
          onChange={(value) => {
            setNote(value);
            changed();
          }}
          maxLength={200}
          error={kopiFieldText(error, 'note')}
        />
      </div>
      <fieldset className="space-y-3">
        <legend className="text-sm font-medium text-slate-200">Barang yang diterima</legend>
        {lines.map((line, index) => {
          const n = index + 1;
          const item = itemOf(line.item_id);
          const at = `${ids.lines}-${index}`;
          return (
            <div key={index} className="grid items-end gap-3 sm:grid-cols-[2fr_1fr_1fr_1fr_auto]" data-testid="kopi-receipt-line">
              <div>
                <label htmlFor={`${at}-item`} className={labelClass}>{`Barang baris ${n}`}</label>
                <select id={`${at}-item`} className={inputClass} value={line.item_id} onChange={(event) => setLine(index, { item_id: event.target.value, entered_in: 'BASE' })}>
                  <option value="">Pilih barang…</option>
                  {usable.map((entry) => (
                    <option key={entry.id} value={entry.id}>
                      {`${visibleText(entry.code)} — ${visibleText(entry.name)}`}
                    </option>
                  ))}
                </select>
                <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `lines.${index}.item_id`)}</p>
              </div>
              <div>
                <label htmlFor={`${at}-unit`} className={labelClass}>{`Satuan baris ${n}`}</label>
                <select id={`${at}-unit`} className={inputClass} value={line.entered_in} onChange={(event) => setLine(index, { entered_in: event.target.value as KopiEnteredIn })}>
                  <option value="BASE">{item ? `${kopiUnitLabel(item.base_unit)} (satuan dasar)` : 'Satuan dasar'}</option>
                  {item?.purchase_unit_name && item.purchase_factor ? (
                    <option value="PURCHASE">{`${visibleText(item.purchase_unit_name)} (= ${formatQuantity(item.purchase_factor, item.base_unit)})`}</option>
                  ) : null}
                </select>
                <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `lines.${index}.entered_in`)}</p>
              </div>
              <div>
                <label htmlFor={`${at}-qty`} className={labelClass}>{`Jumlah baris ${n}`}</label>
                <input id={`${at}-qty`} className={inputClass} value={line.quantity} onChange={(event) => setLine(index, { quantity: event.target.value })} />
                <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `lines.${index}.quantity`)}</p>
              </div>
              <div>
                <label htmlFor={`${at}-total`} className={labelClass}>{`Total biaya baris ${n} (Rp)`}</label>
                <input id={`${at}-total`} className={inputClass} inputMode="numeric" value={line.total_cost} onChange={(event) => setLine(index, { total_cost: event.target.value })} />
                <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `lines.${index}.total_cost`)}</p>
              </div>
              <button
                type="button"
                className={buttonClass.ghost}
                disabled={lines.length === 1}
                onClick={() => {
                  setLines((current) => current.filter((_, at2) => at2 !== index));
                  changed();
                }}
              >
                {`Hapus baris ${n}`}
              </button>
            </div>
          );
        })}
        <button
          type="button"
          className={buttonClass.secondary}
          disabled={lines.length >= MAX_LINES}
          onClick={() => {
            setLines((current) => [...current, EMPTY_LINE]);
            changed();
          }}
        >
          Tambah baris
        </button>
        <p className="text-xs text-slate-400">Isi total yang dibayar untuk seluruh baris, bukan harga per satuan.</p>
      </fieldset>
      <KopiFieldErrors error={error} shown={['received_on', 'note', ...lines.flatMap((_, index) => ['item_id', 'entered_in', 'quantity', 'total_cost'].map((field) => `lines.${index}.${field}`))]} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      {checked ? (
        <div className="space-y-2 rounded-lg border border-white/10 bg-slate-950/40 p-3 text-sm" data-testid="kopi-receipt-preview">
          <p className="font-medium text-white">{`Pratinjau · total ${formatValue(checked.preview.total)}`}</p>
          <ul className="space-y-2">
            {checked.preview.lines.map((line) => (
              <li key={line.line_no} data-testid="kopi-receipt-preview-line" className={line.cost_jump ? 'rounded-md bg-amber-500/10 p-2' : 'p-2'}>
                <span className="text-slate-100">{`${codeOf(line.item_id)} · ${formatQuantity(line.base_quantity, itemOf(line.item_id)?.base_unit ?? '')} · ${formatUnitCost(line.unit_cost)} per ${unitText(line.item_id)}`}</span>
                {line.avg_cost !== null ? <span className="ml-2 text-xs text-slate-400">{`(rata-rata saat ini ${formatUnitCost(line.avg_cost)} per ${unitText(line.item_id)})`}</span> : null}
                {line.cost_jump ? (
                  <p className="mt-1 text-sm font-medium text-amber-200" role="alert">
                    {COST_JUMP_TEXT}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {checked && confirming ? (
        <div className="space-y-2 rounded-lg border border-amber-400/40 bg-amber-500/10 p-3 text-sm" data-testid="kopi-receipt-confirm" role="alertdialog" aria-label="Konfirmasi harga per satuan">
          <p className="font-medium text-amber-100">Periksa sekali lagi harga per satuan dasar:</p>
          <ul className="list-disc pl-5 text-amber-50">
            {checked.preview.lines.map((line) => (
              <li key={line.line_no}>
                {`${codeOf(line.item_id)}: ${formatUnitCost(line.unit_cost)} per ${unitText(line.item_id)}`}
                {line.cost_jump ? ` — ${COST_JUMP_TEXT}` : ''}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => setConfirming(false)}>
              Kembali
            </button>
            <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => void record()}>
              {busy ? 'Menyimpan…' : 'Ya, harga per satuan sudah benar'}
            </button>
          </div>
        </div>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="submit" className={buttonClass.secondary} disabled={busy}>
          Periksa penerimaan
        </button>
        {checked && !confirming ? (
          <button type="button" className={buttonClass.primary} disabled={busy} onClick={() => setConfirming(true)}>
            Simpan penerimaan
          </button>
        ) : null}
      </div>
    </form>
  );
}
