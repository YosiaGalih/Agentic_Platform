'use client';

import { useId, useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { describeClientError } from '@/lib/clientFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import type { DocumentProfile, DocumentProfileInput } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { fieldText, optional, TextField } from './fields';

type Field = keyof DocumentProfileInput;
const FIELDS: readonly Field[] = ['business_name', 'address', 'phone', 'email', 'npwp', 'bank_name', 'bank_account_number', 'bank_account_holder'];
const OPTIONAL: ReadonlySet<Field> = new Set(['phone', 'email', 'npwp']);

function initialValues(from: DocumentProfile | undefined): Record<Field, string> {
  return {
    business_name: from?.business_name ?? '',
    address: from?.address ?? '',
    phone: from?.phone ?? '',
    email: from?.email ?? '',
    npwp: from?.npwp ?? '',
    bank_name: from?.bank_name ?? '',
    bank_account_number: from?.bank_account_number ?? '',
    bank_account_holder: from?.bank_account_holder ?? '',
  };
}

/**
 * A new document profile draft: the business name, address and bank account that quotes, invoices and receipts
 * print. Profiles are never edited; a correction is a new draft, started here from `startFrom` (the active one).
 * The Owner activates it with a fresh sign-in; a quote binds the bank account at submission.
 */
export function DocumentProfileForm({
  businessUnitId,
  startFrom,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  startFrom?: DocumentProfile;
  onSaved: (profile: DocumentProfile) => void;
  onCancel: () => void;
}) {
  const [values, setValues] = useState(() => initialValues(startFrom));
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
    const body: Record<string, string | null> = { business_unit_id: businessUnitId };
    for (const field of FIELDS) {
      body[field] = OPTIONAL.has(field) ? optional(values[field]) : values[field];
    }
    try {
      onSaved(await api.post<DocumentProfile>('/api/v1/client-document-profiles', body));
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const shown = FIELDS.some((field) => fieldText(error, field));
  return (
    <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-3" noValidate data-testid="profile-form">
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField id={`${prefix}-business`} label="Nama usaha" value={values.business_name} onChange={set('business_name')} error={fieldText(error, 'business_name')} maxLength={120} required />
        <TextField id={`${prefix}-phone`} label="Telepon" type="tel" value={values.phone} onChange={set('phone')} error={fieldText(error, 'phone')} maxLength={30} />
        <TextField id={`${prefix}-email`} label="Email" type="email" value={values.email} onChange={set('email')} error={fieldText(error, 'email')} maxLength={254} />
        <TextField id={`${prefix}-npwp`} label="NPWP" value={values.npwp} onChange={set('npwp')} error={fieldText(error, 'npwp')} maxLength={30} />
      </div>
      <TextField id={`${prefix}-address`} label="Alamat" multiline value={values.address} onChange={set('address')} error={fieldText(error, 'address')} maxLength={500} required />
      <div className="grid gap-3 sm:grid-cols-3">
        <TextField id={`${prefix}-bank`} label="Nama bank" value={values.bank_name} onChange={set('bank_name')} error={fieldText(error, 'bank_name')} maxLength={60} required />
        <TextField id={`${prefix}-account`} label="Nomor rekening" inputMode="numeric" value={values.bank_account_number} onChange={set('bank_account_number')} error={fieldText(error, 'bank_account_number')} maxLength={20} required hint="6–20 digit angka, tanpa spasi." />
        <TextField id={`${prefix}-holder`} label="Nama pemilik rekening" value={values.bank_account_holder} onChange={set('bank_account_holder')} error={fieldText(error, 'bank_account_holder')} maxLength={120} required />
      </div>
      {error && !shown ? <ErrorBanner message={describeClientError(error)} /> : null}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menyimpan…' : 'Simpan draf profil'}
        </button>
      </div>
    </form>
  );
}
