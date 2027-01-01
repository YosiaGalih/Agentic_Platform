'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError } from '@/lib/kopiFormat';
import type { KopiCustomer } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { kopiFieldText, optional, TextField } from './fields';

/**
 * Records a customer, or corrects one: a name and, only when it is needed to reach them, a phone number. Who may
 * not see the number (`withPhone`) is not asked for it, and the API would refuse it.
 */
export function CustomerForm({
  businessUnitId,
  customer,
  withPhone = true,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  customer?: KopiCustomer;
  withPhone?: boolean;
  onSaved: (customer: KopiCustomer) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(customer?.name ?? '');
  const [phone, setPhone] = useState(customer?.phone ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const ids = { name: useId(), phone: useId() };

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      onSaved(
        customer
          ? await api.patch<KopiCustomer>(`/api/v1/kopi/customers/${customer.id}`, { expected_version: customer.version, name, ...(withPhone ? { phone: optional(phone) } : {}) })
          : await api.post<KopiCustomer>('/api/v1/kopi/customers', { business_unit_id: businessUnitId, name, phone: optional(phone) }),
      );
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      data-testid="kopi-customer-form"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField id={ids.name} label="Nama pelanggan" value={name} onChange={setName} maxLength={120} required error={kopiFieldText(error, 'name')} hint="Nama orang atau kantor." />
        {withPhone ? (
          <TextField
            id={ids.phone}
            label="Telepon (opsional)"
            value={phone}
            onChange={setPhone}
            type="tel"
            maxLength={30}
            error={kopiFieldText(error, 'phone')}
            hint={customer ? 'Kosongkan bila nomornya tidak perlu disimpan lagi.' : 'Isi hanya bila perlu dihubungi.'}
          />
        ) : null}
      </div>
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={buttonClass.primary} disabled={busy || name.trim() === ''}>
          {customer ? 'Simpan perubahan' : 'Simpan pelanggan'}
        </button>
        <button type="button" className={buttonClass.ghost} onClick={onCancel}>
          Batal
        </button>
      </div>
    </form>
  );
}
