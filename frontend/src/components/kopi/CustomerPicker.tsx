'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiCustomer } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { kopiFieldText, optional, TextField } from './fields';

export interface PickedCustomer {
  id: string;
  name: string;
  phone: string | null;
}

/**
 * Picks the order's customer by name, or records a new one (name, optional phone). The phone is shown only when
 * the API sends it, i.e. to holders of kopi.customers.read.
 */
export function CustomerPicker({
  businessUnitId,
  value,
  onChange,
  label = 'Pelanggan (opsional)',
}: {
  businessUnitId: string;
  value: PickedCustomer | null;
  onChange: (customer: PickedCustomer | null) => void;
  label?: string;
}) {
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<KopiCustomer[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const ids = { query: useId(), name: useId(), phone: useId() };

  if (value) {
    return (
      <div className="flex flex-wrap items-center gap-2 text-sm" data-testid="kopi-customer">
        <span className="text-slate-400">{label.replace(' (opsional)', '')}:</span>
        <span className="text-white">{visibleText(value.name)}</span>
        {value.phone ? <span className="text-slate-400">{visibleText(value.phone)}</span> : null}
        <button type="button" className={buttonClass.ghost} onClick={() => onChange(null)}>
          Lepas pelanggan
        </button>
      </div>
    );
  }

  async function search() {
    setBusy(true);
    setError(undefined);
    try {
      const result = await api.get<{ items: KopiCustomer[] }>('/api/v1/kopi/customers', { business_unit_id: businessUnitId, q: optional(query), status: 'ACTIVE' });
      setFound(result.items);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function create() {
    setBusy(true);
    setError(undefined);
    try {
      const customer = await api.post<KopiCustomer>('/api/v1/kopi/customers', { business_unit_id: businessUnitId, name, phone: optional(phone) });
      setAdding(false);
      setName('');
      setPhone('');
      onChange({ id: customer.id, name: customer.name, phone: customer.phone });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2" data-testid="kopi-customer-picker">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-48 flex-1">
          <TextField id={ids.query} label={label} value={query} onChange={setQuery} maxLength={100} />
        </div>
        <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void search()}>
          Cari pelanggan
        </button>
        <button type="button" className={buttonClass.ghost} onClick={() => setAdding((current) => !current)}>
          {adding ? 'Batal tambah' : 'Pelanggan baru'}
        </button>
      </div>
      {found ? (
        found.length === 0 ? (
          <p className="text-xs text-slate-400">Tidak ada pelanggan dengan nama itu.</p>
        ) : (
          <ul className="flex flex-wrap gap-2">
            {found.map((customer) => (
              <li key={customer.id}>
                <button type="button" className={buttonClass.secondary} onClick={() => onChange({ id: customer.id, name: customer.name, phone: customer.phone })}>
                  {`Pilih ${visibleText(customer.name)}`}
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
      {adding ? (
        <div className="grid gap-2 sm:grid-cols-3">
          <TextField id={ids.name} label="Nama pelanggan" value={name} onChange={setName} maxLength={120} required error={kopiFieldText(error, 'name')} />
          <TextField id={ids.phone} label="Telepon (opsional)" value={phone} onChange={setPhone} type="tel" maxLength={30} error={kopiFieldText(error, 'phone')} />
          <div className="flex items-end">
            <button type="button" className={buttonClass.primary} disabled={busy || name.trim() === ''} onClick={() => void create()}>
              Simpan pelanggan
            </button>
          </div>
        </div>
      ) : null}
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
    </div>
  );
}
