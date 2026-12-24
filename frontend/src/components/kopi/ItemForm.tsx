'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { BASE_UNIT_LABELS, describeKopiError, ITEM_KIND_LABELS, kopiUnitLabel } from '@/lib/kopiFormat';
import type { KopiBaseUnit, KopiItem, KopiItemKind } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, optional, SelectField, TextField } from './fields';

const KINDS: readonly Exclude<KopiItemKind, 'PRODUK_JADI'>[] = ['BAHAN', 'BAHAN_OLAHAN', 'KEMASAN'];
const UNITS: readonly KopiBaseUnit[] = ['GRAM', 'ML', 'PCS'];
const SHOWN = ['code', 'name', 'kind', 'base_unit', 'purchase_unit_name', 'purchase_factor', 'min_stock'];

/**
 * Creates an item, or edits one (name, purchase unit, minimum stock). Code, kind and base unit never change after
 * creation (the API refuses them), so the edit form does not show them as inputs. Quantities are sent as typed:
 * the API checks the decimal format and answers with a field error.
 */
export function ItemForm({
  businessUnitId,
  item,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  item?: KopiItem;
  onSaved: (item: KopiItem) => void;
  onCancel: () => void;
}) {
  const [code, setCode] = useState('');
  const [name, setName] = useState(item?.name ?? '');
  const [kind, setKind] = useState<Exclude<KopiItemKind, 'PRODUK_JADI'>>('BAHAN');
  const [baseUnit, setBaseUnit] = useState<KopiBaseUnit>('GRAM');
  const [purchaseUnit, setPurchaseUnit] = useState(item?.purchase_unit_name ?? '');
  const [purchaseFactor, setPurchaseFactor] = useState(item?.purchase_factor ?? '');
  const [minStock, setMinStock] = useState(item?.min_stock ?? '0');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const ids = { code: useId(), name: useId(), kind: useId(), unit: useId(), purchase: useId(), factor: useId(), min: useId() };
  const unit = item?.base_unit ?? baseUnit;

  async function submit() {
    setBusy(true);
    setError(undefined);
    try {
      if (item) {
        const changes: Record<string, unknown> = { expected_version: item.version };
        if (name !== item.name) changes.name = name;
        if (minStock !== item.min_stock) changes.min_stock = minStock;
        if (purchaseUnit !== (item.purchase_unit_name ?? '')) changes.purchase_unit_name = optional(purchaseUnit);
        if (purchaseFactor !== (item.purchase_factor ?? '')) changes.purchase_factor = optional(purchaseFactor);
        onSaved(await api.patch<KopiItem>(`/api/v1/kopi/items/${item.id}`, changes));
      } else {
        const body = {
          business_unit_id: businessUnitId,
          code,
          name,
          kind,
          base_unit: baseUnit,
          purchase_unit_name: optional(purchaseUnit),
          purchase_factor: optional(purchaseFactor),
          min_stock: minStock,
        };
        onSaved(await api.post<KopiItem>('/api/v1/kopi/items', body));
      }
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      data-testid="kopi-item-form"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        {item ? null : (
          <TextField
            id={ids.code}
            label="Kode"
            value={code}
            onChange={(value) => setCode(value.toUpperCase())}
            maxLength={30}
            required
            error={kopiFieldText(error, 'code')}
            hint="Huruf besar, angka dan garis bawah, mis. SUSU_SAPI. Tidak bisa diubah."
          />
        )}
        <TextField id={ids.name} label="Nama" value={name} onChange={setName} maxLength={120} required error={kopiFieldText(error, 'name')} />
        {item ? null : (
          <>
            <SelectField id={ids.kind} label="Jenis" value={kind} onChange={setKind} options={KINDS.map((value) => ({ value, label: ITEM_KIND_LABELS[value] }))} error={kopiFieldText(error, 'kind')} />
            <SelectField
              id={ids.unit}
              label="Satuan dasar"
              value={baseUnit}
              onChange={setBaseUnit}
              options={UNITS.map((value) => ({ value, label: BASE_UNIT_LABELS[value] }))}
              error={kopiFieldText(error, 'base_unit')}
            />
          </>
        )}
        <TextField
          id={ids.purchase}
          label="Nama satuan beli (opsional)"
          value={purchaseUnit}
          onChange={setPurchaseUnit}
          maxLength={20}
          error={kopiFieldText(error, 'purchase_unit_name')}
          hint="Mis. Karton 1 L atau KG; diisi bersama isinya."
        />
        <TextField
          id={ids.factor}
          label="Isi satuan beli (dalam satuan dasar)"
          value={purchaseFactor}
          onChange={setPurchaseFactor}
          inputMode="text"
          error={kopiFieldText(error, 'purchase_factor')}
          hint={`Berapa ${kopiUnitLabel(unit)} dalam satu satuan beli, mis. 1000.`}
        />
        <TextField
          id={ids.min}
          label="Stok minimum"
          value={minStock}
          onChange={setMinStock}
          inputMode="text"
          error={kopiFieldText(error, 'min_stock')}
          hint={`Dalam ${kopiUnitLabel(unit)}; 0 bila tidak dipantau.`}
        />
      </div>
      <KopiFieldErrors error={error} shown={SHOWN} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menyimpan…' : 'Simpan barang'}
        </button>
      </div>
    </form>
  );
}
