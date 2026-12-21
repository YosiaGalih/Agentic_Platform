'use client';

import { useId, useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { describeClientError } from '@/lib/clientFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import type { Client, ClientInput } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { fieldText, optional, TextField } from './fields';

type Field = keyof ClientInput;
const FIELDS: readonly Field[] = ['display_name', 'contact_name', 'phone', 'email', 'billing_address', 'npwp', 'note'];

function initialValues(client: Client | undefined): Record<Field, string> {
  const details = client?.details;
  return {
    display_name: client?.display_name ?? '',
    contact_name: details?.contact_name ?? '',
    phone: details?.phone ?? '',
    email: details?.email ?? '',
    billing_address: details?.billing_address ?? '',
    npwp: details?.npwp ?? '',
    note: details?.note ?? '',
  };
}

/**
 * Creates a client (`client` absent) or edits one. An edit sends only the fields that changed, with the version
 * it started from (409 `VERSION_CONFLICT` when someone else saved first). The API checks every field (length,
 * hidden characters, phone, e-mail and NPWP shapes) and names each refused one.
 */
export function ClientForm({
  businessUnitId,
  client,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  client?: Client;
  onSaved: (client: Client) => void;
  onCancel: () => void;
}) {
  const [initial] = useState(() => initialValues(client));
  const [values, setValues] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  const prefix = useId();
  useFocusFirstInvalid(form, error);

  function set(field: Field) {
    return (value: string) => setValues((previous) => ({ ...previous, [field]: value }));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      let saved: Client;
      if (client) {
        const changes: Record<string, string | null> = {};
        for (const field of FIELDS) {
          if (values[field] !== initial[field]) {
            changes[field] = field === 'display_name' ? values[field] : optional(values[field]);
          }
        }
        saved = await api.patch<Client>(`/api/v1/clients/${client.id}`, { expected_version: client.version, ...changes });
      } else {
        const body: Record<string, string | null> = { business_unit_id: businessUnitId, display_name: values.display_name };
        for (const field of FIELDS.slice(1)) {
          body[field] = optional(values[field]);
        }
        saved = await api.post<Client>('/api/v1/clients', body);
      }
      onSaved(saved);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const shown = FIELDS.some((field) => fieldText(error, field));
  return (
    <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-3" noValidate data-testid="client-form">
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField id={`${prefix}-name`} label="Nama klien" value={values.display_name} onChange={set('display_name')} error={fieldText(error, 'display_name')} maxLength={120} required />
        <TextField id={`${prefix}-contact`} label="Nama kontak" value={values.contact_name} onChange={set('contact_name')} error={fieldText(error, 'contact_name')} maxLength={120} />
        <TextField id={`${prefix}-phone`} label="Telepon" type="tel" value={values.phone} onChange={set('phone')} error={fieldText(error, 'phone')} maxLength={30} />
        <TextField id={`${prefix}-email`} label="Email" type="email" value={values.email} onChange={set('email')} error={fieldText(error, 'email')} maxLength={254} />
        <TextField id={`${prefix}-npwp`} label="NPWP" value={values.npwp} onChange={set('npwp')} error={fieldText(error, 'npwp')} maxLength={30} hint="15 atau 16 digit; dicetak di invoice bila diisi." />
      </div>
      <TextField id={`${prefix}-address`} label="Alamat penagihan" multiline value={values.billing_address} onChange={set('billing_address')} error={fieldText(error, 'billing_address')} maxLength={500} />
      <TextField id={`${prefix}-note`} label="Catatan" multiline value={values.note} onChange={set('note')} error={fieldText(error, 'note')} maxLength={2000} />
      {error && !shown ? <ErrorBanner message={describeClientError(error)} /> : null}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menyimpan…' : 'Simpan klien'}
        </button>
      </div>
    </form>
  );
}
