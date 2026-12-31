'use client';

import Link from 'next/link';
import { useId, useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { describeKopiError, formatValue } from '@/lib/kopiFormat';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import { useMe } from '@/lib/session';
import type { KopiCustomerRow, KopiRecordStatus } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { CustomerForm } from './CustomerForm';
import { SelectField } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

const STATUS_FILTERS: { value: '' | KopiRecordStatus; label: string }[] = [
  { value: 'ACTIVE', label: 'Aktif' },
  { value: 'ARCHIVED', label: 'Diarsipkan' },
  { value: '', label: 'Semua' },
];

/**
 * The customers of the shop, by name, with what each still owes: finished counter orders that are not paid in full
 * (the API works the amounts out). A phone number shows only to those who may read it.
 */
export function CustomerList() {
  const me = useMe();
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiOrdersRead);
  const [typed, setTyped] = useState('');
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState<'' | KopiRecordStatus>('ACTIVE');
  const [owing, setOwing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const ids = { unit: useId(), query: useId(), status: useId(), owing: useId() };
  const customers = useApiResource<{ items: KopiCustomerRow[] }>(unitId ? '/api/v1/kopi/customers' : null, {
    business_unit_id: unitId ?? undefined,
    q: query || undefined,
    status: status || undefined,
    owing: owing ? 'true' : undefined,
  });
  if (!unitId) {
    return <Forbidden message="Pelanggan terbuka bagi peran yang membaca pesanan KOPI BUKA TUTUP." />;
  }
  const canManage = canKopi(me, PERMISSIONS.kopiOrdersManage, unitId);
  const seesPhone = canKopi(me, PERMISSIONS.kopiCustomersRead, unitId);
  const filtered = query !== '' || owing || status !== 'ACTIVE';

  return (
    <div className="space-y-4">
      <PageHeader
        title="Pelanggan"
        description="Siapa yang membeli dan siapa yang belum membayar. “Belum dibayar” hanya menghitung pesanan langsung yang sudah diserahkan."
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <KopiUnitSelect id={ids.unit} units={units} unitId={unitId} onChange={setUnitId} />
            {canManage && !adding ? (
              <button
                type="button"
                className={buttonClass.primary}
                onClick={() => {
                  setSaved(null);
                  setAdding(true);
                }}
              >
                Pelanggan baru
              </button>
            ) : null}
          </div>
        }
      />
      {saved ? <SuccessBanner message={`${visibleText(saved)} tersimpan.`} /> : null}
      {adding ? (
        <Panel title="Pelanggan baru">
          <CustomerForm
            businessUnitId={unitId}
            onCancel={() => setAdding(false)}
            onSaved={(customer) => {
              setAdding(false);
              setSaved(customer.name);
              customers.reload();
            }}
          />
        </Panel>
      ) : null}
      <Panel>
        <form
          className="mb-4 flex flex-wrap items-end gap-3"
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            setQuery(typed.trim());
          }}
        >
          <div className="min-w-48 flex-1">
            <label htmlFor={ids.query} className={labelClass}>
              Cari nama
            </label>
            <input id={ids.query} type="search" className={inputClass} value={typed} maxLength={100} onChange={(event) => setTyped(event.target.value)} />
          </div>
          <button type="submit" className={buttonClass.secondary}>
            Cari
          </button>
          <SelectField id={ids.status} label="Status" value={status} onChange={setStatus} options={STATUS_FILTERS} />
          <label htmlFor={ids.owing} className="flex items-center gap-2 py-2 text-sm text-slate-200">
            <input id={ids.owing} type="checkbox" checked={owing} onChange={(event) => setOwing(event.target.checked)} />
            Hanya yang belum lunas
          </label>
        </form>
        {customers.error ? (
          <ErrorBanner message={describeKopiError(customers.error)} />
        ) : !customers.data ? (
          <LoadingState />
        ) : customers.data.items.length === 0 ? (
          <EmptyState>{filtered ? 'Tidak ada pelanggan yang cocok.' : 'Belum ada pelanggan. Catat hanya yang perlu dikenali, mis. kantor yang membayar belakangan.'}</EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Nama</th>
                  {seesPhone ? <th className="py-2 pr-3">Telepon</th> : null}
                  <th className="py-2 pr-3 text-right">Belum dibayar</th>
                  <th className="py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {customers.data.items.map((customer) => (
                  <tr key={customer.id} data-testid="kopi-customer-row">
                    <td className="py-2 pr-3">
                      <Link href={`/kopi/customers/${customer.id}`} className="font-medium text-violet-300 hover:text-violet-200">
                        {visibleText(customer.name)}
                      </Link>
                    </td>
                    {seesPhone ? <td className="whitespace-nowrap py-2 pr-3 text-slate-300">{customer.phone ? visibleText(customer.phone) : '—'}</td> : null}
                    <td className="py-2 pr-3 text-right tabular-nums">
                      {customer.unpaid_orders > 0 ? (
                        <span className="text-amber-200">{`${formatValue(customer.owed)} · ${customer.unpaid_orders} pesanan`}</span>
                      ) : (
                        <span className="text-slate-400">—</span>
                      )}
                    </td>
                    <td className="py-2">
                      <Chip tone={customer.status === 'ACTIVE' ? 'success' : 'neutral'}>{customer.status === 'ACTIVE' ? 'Aktif' : 'Diarsipkan'}</Chip>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
