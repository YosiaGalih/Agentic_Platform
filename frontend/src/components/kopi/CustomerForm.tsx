'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { describeKopiError } from '@/lib/kopiFormat';
import type { KopiCustomer } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { kopiFieldText, optional, TextField } from './fields';

/** Records a customer: a name and, only when it is needed to reach them, a phone number. */
export function CustomerForm({ businessUnitId, onSaved, onCancel }: { businessUnitId: string; onSaved: (customer: KopiCustomer) => void; onCancel: () => void }) {
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const ids = { name: useId(), phone: useId() };

  async function save() {
    setBusy(true);
    setError(undefined);
    try {
      onSaved(await api.post<KopiCustomer>('/api/v1/kopi/customers', { business_unit_id: businessUnitId, name, phone: optional(phone) }));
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
        <TextField id={ids.name} label="Nama pelanggan" value={name} onChange={setName} maxLength={120} required error={kopiFieldText(error, 'name')} hint="Nama orang atau kantor. Belum bisa diubah setelah disimpan." />
        <TextField
          id={ids.phone}
          label="Telepon (opsional)"
          value={phone}
          onChange={setPhone}
          type="tel"
          maxLength={30}
          error={kopiFieldText(error, 'phone')}
          hint="Isi hanya bila perlu dihubungi."
        />
      </div>
      {error ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={buttonClass.primary} disabled={busy || name.trim() === ''}>
          Simpan pelanggan
        </button>
        <button type="button" className={buttonClass.ghost} onClick={onCancel}>
          Batal
        </button>
      </div>
    </form>
  );
}
