'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import { useApiResource } from '@/lib/hooks';
import { CHANNEL_KIND_LABELS, describeKopiError, formatPercent, labelOf, RECORD_STATUS_LABELS } from '@/lib/kopiFormat';
import { PERMISSIONS } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { KopiChannel, KopiChannelKind, KopiDiscountPolicy, KopiPromo, KopiSettings as Settings, KopiSupplier } from '@/lib/types';

import { buttonClass, Chip, EmptyState, ErrorBanner, Forbidden, inputClass, labelClass, LoadingState, PageHeader, Panel, SuccessBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, localFieldError, optional, SelectField, TextField } from './fields';
import { KopiUnitSelect, useKopiUnit } from './KopiUnit';

const HOURS = [0, 1, 2, 3, 4, 5, 6];
const KINDS: readonly KopiChannelKind[] = ['LANGSUNG', 'MARKETPLACE'];

/** A whole number 0-100 typed in a percent field, or null. */
function wholePercent(text: string): number | null {
  return /^\d{1,3}$/.test(text.trim()) && Number(text.trim()) <= 100 ? Number(text.trim()) : null;
}

function Feedback({ error, done }: { error: unknown; done: string | null }) {
  return (
    <>
      <KopiFieldErrors error={error} shown={[]} />
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      {done ? <SuccessBanner message={done} /> : null}
    </>
  );
}

/** Runs one settings command and keeps its error or success line. */
function useCommand() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const [done, setDone] = useState<string | null>(null);
  async function run(action: () => Promise<unknown>, success: string): Promise<boolean> {
    setBusy(true);
    setError(undefined);
    setDone(null);
    try {
      await action();
      setDone(success);
      return true;
    } catch (caught) {
      setError(caught);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, done, run };
}

function CutoffPanel({ unitId }: { unitId: string }) {
  const settings = useApiResource<Settings>('/api/v1/kopi/settings', { business_unit_id: unitId });
  const [hour, setHour] = useState<number | null>(null);
  const command = useCommand();
  const id = useId();
  const current = hour ?? settings.data?.day_cutoff_hour ?? 4;
  return (
    <Panel title="Jam pergantian hari usaha">
      {settings.error ? <ErrorBanner message={describeKopiError(settings.error)} /> : null}
      {settings.data ? (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            void command.run(() => api.put('/api/v1/kopi/settings', { business_unit_id: unitId, day_cutoff_hour: current }).then(() => settings.reload()), 'Jam pergantian hari disimpan.');
          }}
        >
          <div>
            <label htmlFor={id} className={labelClass}>
              Hari usaha dimulai pukul (WIB)
            </label>
            <select id={id} className={inputClass} value={current} onChange={(event) => setHour(Number(event.target.value))}>
              {HOURS.map((value) => (
                <option key={value} value={value}>{`${String(value).padStart(2, '0')}:00`}</option>
              ))}
            </select>
          </div>
          <button type="submit" className={buttonClass.primary} disabled={command.busy}>
            Simpan jam
          </button>
          <p className="w-full text-xs text-slate-400">{`Tanggal usaha hari ini: ${settings.data.business_date}. Penjualan lewat tengah malam sebelum jam ini masuk hari usaha sebelumnya. Ubah jam ini siang atau sore hari.`}</p>
        </form>
      ) : (
        <LoadingState />
      )}
      <Feedback error={command.error} done={command.done} />
    </Panel>
  );
}

function PromoList({ channel }: { channel: KopiChannel }) {
  const promos = useApiResource<{ items: KopiPromo[] }>(`/api/v1/kopi/channels/${channel.id}/promos`);
  const [percent, setPercent] = useState('');
  const [starts, setStarts] = useState('');
  const [ends, setEnds] = useState('');
  const command = useCommand();
  const ids = { percent: useId(), starts: useId(), ends: useId() };
  return (
    <div className="space-y-2 border-t border-white/10 pt-3">
      <p className="text-sm font-medium text-slate-200">{`Promo ${visibleText(channel.name)}`}</p>
      {promos.data?.items.length ? (
        <ul className="space-y-1 text-sm">
          {promos.data.items.map((promo) => (
            <li key={promo.id} className="flex flex-wrap items-center gap-2" data-testid="kopi-promo">
              <span>{`${promo.promo_percent}% · ${promo.starts_on} s.d. ${promo.ends_on}`}</span>
              <Chip tone={promo.status === 'ACTIVE' ? 'success' : 'neutral'}>{promo.status === 'ACTIVE' ? 'Aktif' : 'Berakhir'}</Chip>
              {promo.status === 'ACTIVE' ? (
                <button
                  type="button"
                  className={buttonClass.ghost}
                  disabled={command.busy}
                  onClick={() => void command.run(() => api.post(`/api/v1/kopi/channel-promos/${promo.id}/end`).then(() => promos.reload()), 'Promo diakhiri.')}
                >
                  Akhiri promo
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-slate-500">Belum ada promo.</p>
      )}
      <form
        className="grid items-end gap-3 sm:grid-cols-4"
        onSubmit={(event) => {
          event.preventDefault();
          const value = wholePercent(percent);
          void command.run(
            () =>
              value === null
                ? Promise.reject(localFieldError('promo_percent'))
                : api.post(`/api/v1/kopi/channels/${channel.id}/promos`, { promo_percent: value, starts_on: starts, ends_on: ends }).then(() => {
                    setPercent('');
                    promos.reload();
                  }),
            'Promo diterbitkan.',
          );
        }}
      >
        <TextField id={ids.percent} label="Promo (%)" value={percent} onChange={setPercent} inputMode="numeric" error={kopiFieldText(command.error, 'promo_percent')} />
        <TextField id={ids.starts} label="Mulai" type="date" value={starts} onChange={setStarts} error={kopiFieldText(command.error, 'starts_on')} />
        <TextField id={ids.ends} label="Selesai" type="date" value={ends} onChange={setEnds} error={kopiFieldText(command.error, 'ends_on')} />
        <button type="submit" className={buttonClass.secondary} disabled={command.busy}>
          Terbitkan promo
        </button>
      </form>
      <p className="text-xs text-slate-500">Promo ditanggung toko: dipotong dari total pesanan dan penjualan bersih kanal itu. Perlu verifikasi MFA terbaru.</p>
      <Feedback error={command.error} done={command.done} />
    </div>
  );
}

/** One channel; a change reloads the list, which remounts the row, so its success line is shown by the panel. */
function ChannelRow({ channel, onChanged }: { channel: KopiChannel; onChanged: (notice: string) => void }) {
  const [fee, setFee] = useState(channel.fee_percent);
  const command = useCommand();
  const feeId = useId();
  return (
    <li className="space-y-3 rounded-lg border border-white/10 p-3" data-testid="kopi-channel" data-channel-code={channel.code}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium text-white">{visibleText(channel.name)}</p>
          <p className="text-xs text-slate-400">{`${visibleText(channel.code)} · ${labelOf(CHANNEL_KIND_LABELS, channel.kind)} · potongan ${formatPercent(channel.fee_percent)} (versi ${channel.fee_version})`}</p>
        </div>
        <div className="flex items-center gap-2">
          <Chip tone={channel.status === 'ACTIVE' ? 'success' : 'neutral'}>{labelOf(RECORD_STATUS_LABELS, channel.status)}</Chip>
          {channel.status === 'ACTIVE' ? (
            <button
              type="button"
              className={buttonClass.ghost}
              disabled={command.busy}
              onClick={() =>
                void command.run(() => api.patch(`/api/v1/kopi/channels/${channel.id}`, { expected_version: channel.version, status: 'ARCHIVED' }), '').then((ok) => ok && onChanged('Kanal diarsipkan.'))
              }
            >
              Arsipkan kanal
            </button>
          ) : null}
        </div>
      </div>
      {channel.kind === 'MARKETPLACE' && channel.status === 'ACTIVE' ? (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            void command.run(() => api.post(`/api/v1/kopi/channels/${channel.id}/fees`, { fee_percent: fee }), '').then((ok) => ok && onChanged('Potongan platform diterbitkan.'));
          }}
        >
          <TextField id={feeId} label={`Potongan platform ${visibleText(channel.name)} (%)`} value={fee} onChange={setFee} error={kopiFieldText(command.error, 'fee_percent')} />
          <button type="submit" className={buttonClass.secondary} disabled={command.busy}>
            Terbitkan potongan
          </button>
        </form>
      ) : null}
      {channel.kind === 'MARKETPLACE' && channel.status === 'ACTIVE' ? <PromoList channel={channel} /> : null}
      <Feedback error={command.error} done={command.done} />
    </li>
  );
}

function ChannelsPanel({ unitId }: { unitId: string }) {
  const channels = useApiResource<{ items: KopiChannel[] }>('/api/v1/kopi/channels', { business_unit_id: unitId }, { keepPreviousData: true });
  const [notice, setNotice] = useState<string | null>(null);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [kind, setKind] = useState<KopiChannelKind>('LANGSUNG');
  const command = useCommand();
  const ids = { code: useId(), name: useId(), kind: useId() };
  return (
    <Panel title="Kanal penjualan">
      {channels.error ? <ErrorBanner message={describeKopiError(channels.error)} /> : null}
      {channels.data?.items.length === 0 ? <EmptyState>Belum ada kanal.</EmptyState> : null}
      <ul className="space-y-3">
        {(channels.data?.items ?? []).map((channel) => (
          <ChannelRow
            key={`${channel.id}:${channel.version}:${channel.fee_version}`}
            channel={channel}
            onChanged={(text) => {
              setNotice(text);
              channels.reload();
            }}
          />
        ))}
      </ul>
      {notice ? <SuccessBanner message={notice} /> : null}
      <form
        className="mt-4 grid items-end gap-3 sm:grid-cols-4"
        onSubmit={(event) => {
          event.preventDefault();
          void command.run(
            () =>
              api.post('/api/v1/kopi/channels', { business_unit_id: unitId, code, name, kind }).then(() => {
                setCode('');
                setName('');
                channels.reload();
              }),
            'Kanal ditambahkan.',
          );
        }}
      >
        <TextField id={ids.code} label="Kode kanal" value={code} onChange={(value) => setCode(value.toUpperCase())} maxLength={30} error={kopiFieldText(command.error, 'code')} />
        <TextField id={ids.name} label="Nama kanal" value={name} onChange={setName} maxLength={120} error={kopiFieldText(command.error, 'name')} />
        <SelectField id={ids.kind} label="Jenis kanal" value={kind} onChange={setKind} options={KINDS.map((value) => ({ value, label: CHANNEL_KIND_LABELS[value] }))} />
        <button type="submit" className={buttonClass.primary} disabled={command.busy}>
          Tambah kanal
        </button>
      </form>
      <Feedback error={command.error} done={command.done} />
    </Panel>
  );
}

function DiscountPanel({ unitId }: { unitId: string }) {
  const policy = useApiResource<KopiDiscountPolicy>('/api/v1/kopi/discount-policy', { business_unit_id: unitId });
  const [limit, setLimit] = useState<string | null>(null);
  const command = useCommand();
  const id = useId();
  const value = limit ?? String(policy.data?.max_manual_percent ?? '');
  return (
    <Panel title="Kebijakan diskon manual">
      {policy.error ? <ErrorBanner message={describeKopiError(policy.error)} /> : null}
      {policy.data ? (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            void command.run(
              () => {
                const percent = wholePercent(value);
                return percent === null
                  ? Promise.reject(localFieldError('max_manual_percent'))
                  : api.post('/api/v1/kopi/discount-policy', { business_unit_id: unitId, max_manual_percent: percent }).then(() => policy.reload());
              },
              'Kebijakan diskon diterbitkan.',
            );
          }}
        >
          <TextField id={id} label="Diskon manual tanpa persetujuan, paling banyak (%)" value={value} onChange={setLimit} inputMode="numeric" error={kopiFieldText(command.error, 'max_manual_percent')} />
          <button type="submit" className={buttonClass.primary} disabled={command.busy}>
            Terbitkan kebijakan
          </button>
          <p className="w-full text-xs text-slate-400">
            {policy.data.version_number === null ? 'Belum pernah diterbitkan: berlaku 10%.' : `Versi ${policy.data.version_number}. Diskon di atas batas perlu persetujuan Owner.`}
          </p>
        </form>
      ) : (
        <LoadingState />
      )}
      <Feedback error={command.error} done={command.done} />
    </Panel>
  );
}

function SuppliersPanel({ unitId }: { unitId: string }) {
  const suppliers = useApiResource<{ items: KopiSupplier[] }>('/api/v1/kopi/suppliers', { business_unit_id: unitId });
  const [name, setName] = useState('');
  const [note, setNote] = useState('');
  const command = useCommand();
  const ids = { name: useId(), note: useId() };
  return (
    <Panel title="Pemasok">
      {suppliers.error ? <ErrorBanner message={describeKopiError(suppliers.error)} /> : null}
      {suppliers.data?.items.length === 0 ? <EmptyState>Belum ada pemasok.</EmptyState> : null}
      <ul className="space-y-2">
        {(suppliers.data?.items ?? []).map((supplier) => (
          <li key={supplier.id} className="flex flex-wrap items-center justify-between gap-2 text-sm" data-testid="kopi-supplier">
            <span>
              <span className="text-white">{visibleText(supplier.name)}</span>
              {supplier.note ? <span className="ml-2 text-xs text-slate-400">{visibleText(supplier.note)}</span> : null}
            </span>
            <span className="flex items-center gap-2">
              <Chip tone={supplier.status === 'ACTIVE' ? 'success' : 'neutral'}>{labelOf(RECORD_STATUS_LABELS, supplier.status)}</Chip>
              {supplier.status === 'ACTIVE' ? (
                <button
                  type="button"
                  className={buttonClass.ghost}
                  disabled={command.busy}
                  onClick={() =>
                    void command.run(() => api.patch(`/api/v1/kopi/suppliers/${supplier.id}`, { expected_version: supplier.version, status: 'ARCHIVED' }).then(() => suppliers.reload()), 'Pemasok diarsipkan.')
                  }
                >
                  Arsipkan
                </button>
              ) : null}
            </span>
          </li>
        ))}
      </ul>
      <form
        className="mt-4 grid items-end gap-3 sm:grid-cols-3"
        onSubmit={(event) => {
          event.preventDefault();
          void command.run(
            () =>
              api.post('/api/v1/kopi/suppliers', { business_unit_id: unitId, name, note: optional(note) }).then(() => {
                setName('');
                setNote('');
                suppliers.reload();
              }),
            'Pemasok ditambahkan.',
          );
        }}
      >
        <TextField id={ids.name} label="Nama pemasok" value={name} onChange={setName} maxLength={120} error={kopiFieldText(command.error, 'name')} />
        <TextField id={ids.note} label="Catatan pemasok (opsional)" value={note} onChange={setNote} maxLength={500} error={kopiFieldText(command.error, 'note')} />
        <button type="submit" className={buttonClass.primary} disabled={command.busy}>
          Tambah pemasok
        </button>
      </form>
      <Feedback error={command.error} done={command.done} />
    </Panel>
  );
}

/**
 * Pengaturan Kopi (kopi.catalog.manage): the business-day cutoff hour, channels with their platform fee and
 * platform-paid promos (step-up), the manual discount limit, and suppliers. Every value is versioned by the API;
 * orders already taken keep the values they were taken with.
 */
export function KopiSettings() {
  const { units, unitId, setUnitId } = useKopiUnit(PERMISSIONS.kopiCatalogManage);
  const selectId = useId();
  if (!unitId) {
    return <Forbidden message="Pengaturan Kopi hanya terbuka bagi peran yang mengelola katalog KOPI BUKA TUTUP." />;
  }
  return (
    <div className="space-y-6" key={unitId}>
      <PageHeader
        title="Pengaturan Kopi"
        description="Jam pergantian hari, kanal penjualan, promo, batas diskon dan pemasok."
        actions={<KopiUnitSelect id={selectId} units={units} unitId={unitId} onChange={setUnitId} />}
      />
      <CutoffPanel unitId={unitId} />
      <ChannelsPanel unitId={unitId} />
      <DiscountPanel unitId={unitId} />
      <SuppliersPanel unitId={unitId} />
    </div>
  );
}
