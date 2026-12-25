'use client';

import { useId, useRef, useState, type FormEvent } from 'react';

import { api } from '@/lib/api';
import { describeClientError, ITEM_KIND_LABELS, LINE_UNIT_LABELS, rupiahPreview } from '@/lib/clientFormat';
import { useFocusFirstInvalid } from '@/lib/hooks';
import type { ItemKind, LineUnit, RateCard, RateCardItemInput } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass } from '../ui';
import { fieldText, optional, OtherFieldErrors, readRupiahFields, TextField, wholeNumber } from './fields';

interface ItemDraft {
  key: number;
  code: string;
  kind: ItemKind;
  name: string;
  description: string;
  price: string;
  unit: LineUnit;
  duration: string;
  allowance: string;
  createsVideo: boolean;
}

const ADDON_UNITS: readonly LineUnit[] = ['PER_ITEM', 'PER_REVISION', 'PER_10_SECONDS'];
const MAX_ITEMS = 50;

function blankItem(key: number): ItemDraft {
  return { key, code: '', kind: 'PACKAGE', name: '', description: '', price: '', unit: 'PER_PACKAGE', duration: '', allowance: '2', createsVideo: true };
}

function draftsFrom(card: RateCard | undefined): ItemDraft[] {
  if (!card || card.items.length === 0) {
    return [blankItem(0)];
  }
  return card.items.map((item, index) => ({
    key: index,
    code: item.code,
    kind: item.kind,
    name: item.name,
    description: item.description ?? '',
    price: item.unit_price,
    unit: item.unit,
    duration: item.base_duration_s === null ? '' : String(item.base_duration_s),
    allowance: item.revision_allowance === null ? '' : String(item.revision_allowance),
    createsVideo: item.creates_video,
  }));
}

function itemInput(draft: ItemDraft, price: string): RateCardItemInput {
  const isPackage = draft.kind === 'PACKAGE';
  const makesVideo = isPackage || (draft.unit === 'PER_ITEM' && draft.createsVideo);
  return {
    code: draft.code.trim(),
    kind: draft.kind,
    name: draft.name,
    description: optional(draft.description),
    unit_price: price,
    unit: isPackage ? 'PER_PACKAGE' : draft.unit,
    base_duration_s: isPackage ? wholeNumber(draft.duration) : null,
    revision_allowance: makesVideo ? wholeNumber(draft.allowance) : null,
    creates_video: makesVideo,
  };
}

function ItemFields({
  draft,
  index,
  error,
  onChange,
  onRemove,
}: {
  draft: ItemDraft;
  index: number;
  error: unknown;
  onChange: (draft: ItemDraft) => void;
  onRemove: (() => void) | null;
}) {
  const prefix = useId();
  const at = (field: string) => fieldText(error, `items.${index}.${field}`);
  const set = (patch: Partial<ItemDraft>) => onChange({ ...draft, ...patch });
  const isPackage = draft.kind === 'PACKAGE';
  const makesVideo = isPackage || (draft.unit === 'PER_ITEM' && draft.createsVideo);
  return (
    <fieldset data-testid="rate-card-item" className="space-y-3 rounded-lg border border-white/10 p-3">
      <legend className="px-1 text-xs font-medium text-slate-300">{`Item ${index + 1}`}</legend>
      <div className="grid gap-3 sm:grid-cols-3">
        <TextField id={`${prefix}-code`} label="Kode" value={draft.code} onChange={(code) => set({ code: code.toUpperCase() })} error={at('code')} maxLength={30} hint="Huruf besar, angka dan _ (2–30)." />
        <div>
          <label htmlFor={`${prefix}-kind`} className={labelClass}>
            Jenis
          </label>
          <select
            id={`${prefix}-kind`}
            className={inputClass}
            value={draft.kind}
            onChange={(event) => {
              const kind = event.target.value as ItemKind;
              set(kind === 'PACKAGE' ? { kind, unit: 'PER_PACKAGE', allowance: draft.allowance || '2' } : { kind, unit: 'PER_ITEM', createsVideo: false, duration: '' });
            }}
          >
            {(['PACKAGE', 'ADDON'] as const).map((kind) => (
              <option key={kind} value={kind}>
                {ITEM_KIND_LABELS[kind]}
              </option>
            ))}
          </select>
        </div>
        <TextField id={`${prefix}-price`} label="Harga (Rp)" inputMode="numeric" value={draft.price} onChange={(price) => set({ price })} error={at('unit_price')} maxLength={20} hint={rupiahPreview(draft.price)} />
      </div>
      <TextField id={`${prefix}-name`} label="Nama" value={draft.name} onChange={(name) => set({ name })} error={at('name')} maxLength={120} />
      <TextField id={`${prefix}-description`} label="Deskripsi" multiline rows={2} value={draft.description} onChange={(description) => set({ description })} error={at('description')} maxLength={1000} />
      <div className="grid gap-3 sm:grid-cols-3">
        {isPackage ? (
          <TextField id={`${prefix}-duration`} label="Durasi dasar (detik)" inputMode="numeric" value={draft.duration} onChange={(duration) => set({ duration })} error={at('base_duration_s')} maxLength={4} />
        ) : (
          <div>
            <label htmlFor={`${prefix}-unit`} className={labelClass}>
              Satuan
            </label>
            <select id={`${prefix}-unit`} className={inputClass} value={draft.unit} onChange={(event) => set({ unit: event.target.value as LineUnit })}>
              {ADDON_UNITS.map((unit) => (
                <option key={unit} value={unit}>
                  {LINE_UNIT_LABELS[unit]}
                </option>
              ))}
            </select>
          </div>
        )}
        {!isPackage && draft.unit === 'PER_ITEM' ? (
          <label className="flex items-center gap-2 self-end text-sm text-slate-200">
            <input type="checkbox" checked={draft.createsVideo} onChange={(event) => set({ createsVideo: event.target.checked, allowance: event.target.checked ? draft.allowance || '1' : draft.allowance })} />
            Membuat video
          </label>
        ) : null}
        {makesVideo ? (
          <TextField id={`${prefix}-allowance`} label="Jatah revisi" inputMode="numeric" value={draft.allowance} onChange={(allowance) => set({ allowance })} error={at('revision_allowance')} maxLength={2} />
        ) : null}
      </div>
      {onRemove ? (
        <div className="flex justify-end">
          <button type="button" className={buttonClass.ghost} onClick={onRemove}>
            Hapus item
          </button>
        </div>
      ) : null}
    </fieldset>
  );
}

/**
 * Writes a rate card draft: a new version (`card` absent, POST) or a correction of a draft (`card`, PUT with the
 * version it started from). Prices go as strings; the API checks every item and the Owner activates the draft
 * (with a fresh sign-in) before quotes can use it.
 */
export function RateCardEditor({
  businessUnitId,
  card,
  startFrom,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  /** The draft being corrected. */
  card?: RateCard;
  /** A card whose limits and items a new draft starts from (usually the active one). */
  startFrom?: RateCard;
  onSaved: (card: RateCard, created: boolean) => void;
  onCancel: () => void;
}) {
  const source = card ?? startFrom;
  const [maxDiscount, setMaxDiscount] = useState(source ? String(source.max_discount_percent) : '20');
  const [dp, setDp] = useState(source ? String(source.default_dp_percent) : '50');
  const [items, setItems] = useState<ItemDraft[]>(() => draftsFrom(source));
  const [nextKey, setNextKey] = useState(() => draftsFrom(source).length);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  const prefix = useId();
  useFocusFirstInvalid(form, error);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const read = readRupiahFields(Object.fromEntries(items.map((draft, index) => [`items.${index}.unit_price`, draft.price])));
    if (read.error) {
      setError(read.error);
      return;
    }
    const prices = read.amounts;
    setBusy(true);
    setError(undefined);
    const limits = {
      max_discount_percent: wholeNumber(maxDiscount),
      default_dp_percent: wholeNumber(dp),
      items: items.map((draft, index) => itemInput(draft, prices[`items.${index}.unit_price`] ?? '')),
    };
    try {
      const saved = card
        ? await api.put<RateCard>(`/api/v1/client-rate-cards/${card.id}`, { expected_version: card.version, ...limits })
        : await api.post<RateCard>('/api/v1/client-rate-cards', { business_unit_id: businessUnitId, ...limits });
      onSaved(saved, !card);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const shownFields = ['max_discount_percent', 'default_dp_percent', ...items.flatMap((_, index) => ['code', 'unit_price', 'name', 'description', 'base_duration_s', 'revision_allowance'].map((field) => `items.${index}.${field}`))];
  const anyShown = shownFields.some((field) => fieldText(error, field));
  return (
    <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-4" noValidate data-testid="rate-card-editor">
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField id={`${prefix}-discount`} label="Diskon maksimal (%)" inputMode="numeric" value={maxDiscount} onChange={setMaxDiscount} error={fieldText(error, 'max_discount_percent')} maxLength={2} hint="0–50. Penawaran tidak boleh memberi diskon lebih besar." />
        <TextField id={`${prefix}-dp`} label="DP bawaan (%)" inputMode="numeric" value={dp} onChange={setDp} error={fieldText(error, 'default_dp_percent')} maxLength={3} hint="0–100, kelipatan 5." />
      </div>
      {items.map((draft, index) => (
        <ItemFields
          key={draft.key}
          draft={draft}
          index={index}
          error={error}
          onChange={(changed) => setItems((previous) => previous.map((item) => (item.key === changed.key ? changed : item)))}
          onRemove={items.length > 1 ? () => setItems((previous) => previous.filter((item) => item.key !== draft.key)) : null}
        />
      ))}
      {items.length < MAX_ITEMS ? (
        <button
          type="button"
          className={buttonClass.secondary}
          onClick={() => {
            setItems((previous) => [...previous, { ...blankItem(nextKey), kind: 'ADDON', unit: 'PER_ITEM', createsVideo: false }]);
            setNextKey((value) => value + 1);
          }}
        >
          Tambah item
        </button>
      ) : null}
      <OtherFieldErrors error={error} shown={shownFields} />
      {error && !anyShown ? <ErrorBanner message={describeClientError(error)} /> : null}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menyimpan…' : 'Simpan draf rate card'}
        </button>
      </div>
    </form>
  );
}
