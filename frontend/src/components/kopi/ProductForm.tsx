'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError, PRODUCT_KIND_LABELS } from '@/lib/kopiFormat';
import type { KopiProduct, KopiProductKind } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, SelectField, TextField } from './fields';

const KINDS: readonly KopiProductKind[] = ['RACIK', 'STOK'];

/** A whole number typed in the position field, or null. */
function position(text: string): number | null {
  return /^\d{1,5}$/.test(text.trim()) ? Number(text.trim()) : null;
}

/**
 * Creates a product (RACIK: made per order from its recipe; STOK: made in batches, the API adds its finished-goods
 * item PJ_<code>), or renames, reorders or archives one. Code and kind never change after creation.
 */
export function ProductForm({
  businessUnitId,
  product,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  product?: KopiProduct;
  onSaved: (product: KopiProduct) => void;
  onCancel: () => void;
}) {
  const [code, setCode] = useState('');
  const [name, setName] = useState(product?.name ?? '');
  const [kind, setKind] = useState<KopiProductKind>('RACIK');
  const [order, setOrder] = useState(String(product?.position ?? 0));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const ids = { code: useId(), name: useId(), kind: useId(), order: useId() };

  async function submit(archive = false) {
    setBusy(true);
    setError(undefined);
    try {
      if (product) {
        const changes: Record<string, unknown> = { expected_version: product.version };
        if (archive) changes.status = 'ARCHIVED';
        if (name !== product.name) changes.name = name;
        const at = position(order);
        if (at !== null && at !== product.position) changes.position = at;
        onSaved(await api.patch<KopiProduct>(`/api/v1/kopi/products/${product.id}`, changes));
      } else {
        onSaved(await api.post<KopiProduct>('/api/v1/kopi/products', { business_unit_id: businessUnitId, code, name, kind, position: position(order) ?? 0 }));
      }
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        {product ? null : (
          <TextField
            id={ids.code}
            label="Kode produk"
            value={code}
            onChange={(value) => setCode(value.toUpperCase())}
            maxLength={27}
            required
            error={kopiFieldText(error, 'code')}
            hint="Mis. KOPI_SUSU. Tidak bisa diubah."
          />
        )}
        <TextField id={ids.name} label="Nama produk" value={name} onChange={setName} maxLength={120} required error={kopiFieldText(error, 'name')} />
        {product ? null : (
          <SelectField id={ids.kind} label="Jenis produk" value={kind} onChange={setKind} options={KINDS.map((value) => ({ value, label: PRODUCT_KIND_LABELS[value] }))} />
        )}
        <TextField id={ids.order} label="Urutan di menu" value={order} onChange={setOrder} inputMode="numeric" error={kopiFieldText(error, 'position')} />
      </div>
      <KopiFieldErrors error={error} shown={['code', 'name', 'position']} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex flex-wrap justify-end gap-2">
        {product && product.status === 'ACTIVE' ? (
          <button type="button" className={buttonClass.danger} disabled={busy} onClick={() => void submit(true)}>
            Arsipkan produk
          </button>
        ) : null}
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menyimpan…' : 'Simpan produk'}
        </button>
      </div>
    </form>
  );
}
