'use client';

import { useId, useMemo, useRef, useState, type FormEvent } from 'react';

import { api, ApiError } from '@/lib/api';
import { describeClientError, formatRupiah, LINE_UNIT_LABELS } from '@/lib/clientFormat';
import { useApiResource, useFocusFirstInvalid } from '@/lib/hooks';
import { isUuid, visibleText } from '@/lib/safeText';
import type { Client, FieldError, Quote, QuoteContentInput, RateCard, RateCardItem } from '@/lib/types';

import { buttonClass, ErrorBanner, inputClass, labelClass, LoadingState } from '../ui';
import { fieldText, optional, OtherFieldErrors, TextField, wholeNumber } from './fields';
import { QuoteTotals } from './QuoteTotals';

interface LineDraft {
  key: number;
  itemCode: string;
  quantity: string;
  allowance: string;
  /** Kept from an additional quote's extra-revision line; chosen in the project view (Phase 4 M2). */
  targetVideoId: string | null;
}

interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

const MAX_LINES = 50;

function linesFrom(quote: Quote | undefined): LineDraft[] {
  if (!quote) {
    return [{ key: 0, itemCode: '', quantity: '1', allowance: '', targetVideoId: null }];
  }
  return quote.current_version.lines.map((line, index) => ({
    key: index,
    itemCode: line.item_code,
    quantity: String(line.quantity),
    allowance: line.revision_allowance === null ? '' : String(line.revision_allowance),
    targetVideoId: line.target_video?.id ?? null,
  }));
}

function itemLabel(item: RateCardItem): string {
  return `${visibleText(item.name)} (${visibleText(item.code)}) — ${formatRupiah(item.unit_price)} ${LINE_UNIT_LABELS[item.unit] ?? ''}`;
}

/** The active rate card of the unit: the only source of items and prices (the API copies them, never typed). */
function useActiveCard(businessUnitId: string) {
  const query = useMemo(() => ({ business_unit_id: businessUnitId, status: 'ACTIVE', limit: 1 }), [businessUnitId]);
  const result = useApiResource<Page<RateCard>>('/api/v1/client-rate-cards', query);
  return { card: result.data?.items[0] ?? null, loaded: result.data !== undefined, error: result.error };
}

function ClientPicker({
  businessUnitId,
  clientId,
  onChange,
  error,
}: {
  businessUnitId: string;
  clientId: string;
  onChange: (id: string) => void;
  error?: string;
}) {
  const id = useId();
  const query = useMemo(() => ({ business_unit_id: businessUnitId, status: 'ACTIVE', limit: 50 }), [businessUnitId]);
  const clients = useApiResource<Page<Client>>('/api/v1/clients', query);
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        Klien
      </label>
      <select id={id} className={inputClass} value={clientId} onChange={(event) => onChange(event.target.value)} aria-invalid={error ? true : undefined}>
        <option value="">Pilih klien</option>
        {(clients.data?.items ?? []).map((client) => (
          <option key={client.id} value={client.id}>
            {visibleText(client.display_name)}
          </option>
        ))}
      </select>
      {error ? <p className="mt-1 text-xs text-rose-300">{error}</p> : null}
    </div>
  );
}

function FixedClient({ clientId }: { clientId: string }) {
  const client = useApiResource<Client>(`/api/v1/clients/${clientId}`);
  return (
    <div>
      <p className={labelClass}>Klien</p>
      <p className="text-sm text-slate-100">{client.data ? visibleText(client.data.display_name) : client.error ? describeClientError(client.error) : 'Memuat…'}</p>
    </div>
  );
}

function LineFields({
  draft,
  index,
  items,
  error,
  onChange,
  onRemove,
}: {
  draft: LineDraft;
  index: number;
  items: RateCardItem[];
  error: unknown;
  onChange: (draft: LineDraft) => void;
  onRemove: (() => void) | null;
}) {
  const prefix = useId();
  const item = items.find((candidate) => candidate.code === draft.itemCode);
  const at = (field: string) => fieldText(error, `lines.${index}.${field}`);
  const itemError = at('item_code');
  const known = draft.itemCode === '' || item !== undefined;
  return (
    <fieldset data-testid="quote-line" className="space-y-3 rounded-lg border border-white/10 p-3">
      <legend className="px-1 text-xs font-medium text-slate-300">{`Baris ${index + 1}`}</legend>
      <div>
        <label htmlFor={`${prefix}-item`} className={labelClass}>
          Item
        </label>
        <select
          id={`${prefix}-item`}
          className={inputClass}
          value={draft.itemCode}
          aria-invalid={itemError ? true : undefined}
          onChange={(event) => {
            const chosen = items.find((candidate) => candidate.code === event.target.value);
            onChange({
              ...draft,
              itemCode: event.target.value,
              allowance: chosen?.creates_video && chosen.revision_allowance !== null ? String(chosen.revision_allowance) : '',
            });
          }}
        >
          <option value="">Pilih item</option>
          {known ? null : <option value={draft.itemCode}>{`${visibleText(draft.itemCode)} (tidak ada di rate card aktif)`}</option>}
          {items.map((candidate) => (
            <option key={candidate.code} value={candidate.code}>
              {itemLabel(candidate)}
            </option>
          ))}
        </select>
        {itemError ? <p className="mt-1 text-xs text-rose-300">{itemError}</p> : null}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField id={`${prefix}-quantity`} label="Jumlah" inputMode="numeric" value={draft.quantity} onChange={(quantity) => onChange({ ...draft, quantity })} error={at('quantity')} maxLength={3} />
        {item?.creates_video || (!item && draft.allowance !== '') ? (
          <TextField
            id={`${prefix}-allowance`}
            label="Jatah revisi per video"
            inputMode="numeric"
            value={draft.allowance}
            onChange={(allowance) => onChange({ ...draft, allowance })}
            error={at('revision_allowance')}
            maxLength={2}
          />
        ) : null}
      </div>
      {onRemove ? (
        <div className="flex justify-end">
          <button type="button" className={buttonClass.ghost} onClick={onRemove}>
            Hapus baris
          </button>
        </div>
      ) : null}
    </fieldset>
  );
}

const SHOWN_FIELDS = ['title', 'discount_percent', 'dp_percent', 'delivery_due', 'valid_until', 'scope', 'exclusions', 'client_note', 'client_id'];

/**
 * Writes a quote: a new BASE quote (`quote` absent; POST with an idempotency key per intent) or a version of an
 * existing one (POST `/versions` with the quote version it started from). Items and prices come only from the
 * unit's active rate card, and every total comes back from the API: the browser computes no money, and an edit
 * marks the shown totals as stale until "Simpan draf" brings the new ones.
 */
export function QuoteEditor({
  businessUnitId,
  quote,
  clientId: fixedClientId,
  onSaved,
  onCancel,
}: {
  businessUnitId: string;
  quote?: Quote;
  /** The client of a new quote, from the address; without it the editor offers a client picker. */
  clientId?: string | null;
  onSaved: (quote: Quote) => void;
  onCancel: () => void;
}) {
  const { card, loaded, error: cardError } = useActiveCard(businessUnitId);
  const current = quote?.current_version;
  const [clientId, setClientId] = useState(fixedClientId && isUuid(fixedClientId) ? fixedClientId : '');
  const [title, setTitle] = useState(current?.title ?? '');
  const [scope, setScope] = useState(current?.scope ?? '');
  const [exclusions, setExclusions] = useState(current?.exclusions ?? '');
  const [clientNote, setClientNote] = useState(current?.client_note ?? '');
  const [discount, setDiscount] = useState(current ? String(current.discount_percent) : '0');
  const [dp, setDp] = useState<string | null>(current ? String(current.dp_percent) : null);
  const [deliveryDue, setDeliveryDue] = useState(current?.delivery_due ?? '');
  const [validUntil, setValidUntil] = useState(current?.valid_until ?? '');
  const [lines, setLines] = useState<LineDraft[]>(() => linesFrom(quote));
  const [nextKey, setNextKey] = useState(() => linesFrom(quote).length);
  const [dirty, setDirty] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const form = useRef<HTMLFormElement>(null);
  const prefix = useId();
  useFocusFirstInvalid(form, error);
  const additional = quote?.kind === 'ADDITIONAL';
  const items = card?.items ?? [];

  /** Any change: the shown totals are stale and a retry of a create is a new intent. */
  function touch<T>(setter: (value: T) => void) {
    return (value: T) => {
      setter(value);
      setDirty(true);
      setIdempotencyKey(crypto.randomUUID());
    };
  }

  function content(): QuoteContentInput {
    return {
      title,
      scope: optional(scope),
      exclusions: optional(exclusions),
      client_note: optional(clientNote),
      discount_percent: wholeNumber(discount) ?? 0,
      dp_percent: additional ? null : dp === null ? (card?.default_dp_percent ?? null) : wholeNumber(dp),
      delivery_due: deliveryDue,
      valid_until: validUntil === '' ? null : validUntil,
      lines: lines.map((line) => {
        const item = items.find((candidate) => candidate.code === line.itemCode);
        const makesVideo = item ? item.creates_video : line.allowance !== '';
        return {
          item_code: line.itemCode,
          quantity: wholeNumber(line.quantity) ?? 0,
          revision_allowance: makesVideo ? wholeNumber(line.allowance) : null,
          target_video_id: line.targetVideoId,
        };
      }),
    };
  }

  /** Number fields typed as something other than a whole number ("10%", "12,5"): refused here, never sent as
   *  another value (0 % or the default DP would change the price the client sees). */
  function unwholeFields(): FieldError[] {
    const refused = (field: string): FieldError => ({ field, code: 'not_whole_number' });
    const errors: FieldError[] = [];
    if (discount.trim() !== '' && wholeNumber(discount) === null) {
      errors.push(refused('discount_percent'));
    }
    if (!additional && dp !== null && wholeNumber(dp) === null) {
      errors.push(refused('dp_percent'));
    }
    lines.forEach((line, index) => {
      if (wholeNumber(line.quantity) === null) {
        errors.push(refused(`lines.${index}.quantity`));
      }
      if (line.allowance.trim() !== '' && wholeNumber(line.allowance) === null) {
        errors.push(refused(`lines.${index}.revision_allowance`));
      }
    });
    return errors;
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const unwhole = unwholeFields();
    if (unwhole.length > 0) {
      setError(new ApiError(422, 'VALIDATION_FAILED', 'Periksa angka yang diisi.', null, unwhole));
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const saved = quote
        ? await api.post<Quote>(`/api/v1/client-quotes/${quote.id}/versions`, { expected_version: quote.version, ...content() })
        : await api.post<Quote>('/api/v1/client-quotes', { kind: 'BASE', client_id: clientId === '' ? null : clientId, ...content() }, { idempotencyKey });
      setDirty(false);
      setBusy(false);
      onSaved(saved);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const lineFields = lines.flatMap((_, index) => ['item_code', 'quantity', 'revision_allowance'].map((field) => `lines.${index}.${field}`));
  const shown = [...SHOWN_FIELDS, ...lineFields];
  const anyShown = shown.some((field) => fieldText(error, field));
  return (
    <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-4" noValidate data-testid="quote-editor">
      {quote && quote.status !== 'DRAFT' ? (
        <p className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
          Menyimpan membuat versi baru: penawaran kembali menjadi draf dan perlu diajukan ulang ke Owner.
        </p>
      ) : null}
      {quote ? null : fixedClientId && isUuid(fixedClientId) ? (
        <FixedClient clientId={fixedClientId} />
      ) : (
        <ClientPicker businessUnitId={businessUnitId} clientId={clientId} onChange={touch(setClientId)} error={fieldText(error, 'client_id')} />
      )}
      <TextField id={`${prefix}-title`} label="Judul penawaran" value={title} onChange={touch(setTitle)} error={fieldText(error, 'title')} maxLength={200} required />
      {cardError ? <ErrorBanner message={describeClientError(cardError)} /> : null}
      {!loaded && !cardError ? <LoadingState label="Memuat rate card aktif…" /> : null}
      {loaded && !card ? (
        <ErrorBanner message="Belum ada rate card aktif di unit ini. Owner perlu mengaktifkan rate card sebelum penawaran dibuat." />
      ) : null}
      {lines.map((line, index) => (
        <LineFields
          key={line.key}
          draft={line}
          index={index}
          items={items}
          error={error}
          onChange={touch((changed: LineDraft) => setLines((previous) => previous.map((entry) => (entry.key === changed.key ? changed : entry))))}
          onRemove={lines.length > 1 ? () => touch(setLines)(lines.filter((entry) => entry.key !== line.key)) : null}
        />
      ))}
      {fieldText(error, 'lines') ? <p className="text-sm text-rose-300">{fieldText(error, 'lines')}</p> : null}
      {lines.length < MAX_LINES ? (
        <button
          type="button"
          className={buttonClass.secondary}
          onClick={() => {
            touch(setLines)([...lines, { key: nextKey, itemCode: '', quantity: '1', allowance: '', targetVideoId: null }]);
            setNextKey((value) => value + 1);
          }}
        >
          Tambah baris
        </button>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField
          id={`${prefix}-discount`}
          label="Diskon (%)"
          inputMode="numeric"
          value={discount}
          onChange={touch(setDiscount)}
          error={fieldText(error, 'discount_percent')}
          maxLength={3}
          hint={card ? `Maksimal ${card.max_discount_percent}% (rate card aktif).` : undefined}
        />
        {additional ? null : (
          <TextField
            id={`${prefix}-dp`}
            label="DP (%)"
            inputMode="numeric"
            value={dp ?? (card ? String(card.default_dp_percent) : '')}
            onChange={touch((value: string) => setDp(value))}
            error={fieldText(error, 'dp_percent')}
            maxLength={3}
            hint="Kelipatan 5."
          />
        )}
        <TextField id={`${prefix}-due`} label="Tenggat pengiriman" type="date" value={deliveryDue} onChange={touch(setDeliveryDue)} error={fieldText(error, 'delivery_due')} required />
        <TextField
          id={`${prefix}-valid`}
          label="Berlaku sampai"
          type="date"
          value={validUntil}
          onChange={touch(setValidUntil)}
          error={fieldText(error, 'valid_until')}
          hint="Kosong: 14 hari sejak hari ini (WIB)."
        />
      </div>
      <TextField id={`${prefix}-scope`} label="Lingkup pekerjaan" multiline rows={4} value={scope} onChange={touch(setScope)} error={fieldText(error, 'scope')} maxLength={4000} />
      <TextField id={`${prefix}-exclusions`} label="Tidak termasuk" multiline value={exclusions} onChange={touch(setExclusions)} error={fieldText(error, 'exclusions')} maxLength={2000} />
      <TextField id={`${prefix}-note`} label="Catatan untuk klien" multiline value={clientNote} onChange={touch(setClientNote)} error={fieldText(error, 'client_note')} maxLength={1000} />
      {current ? (
        <QuoteTotals version={current} stale={dirty} />
      ) : (
        <p className="text-sm text-slate-400">Total dihitung sistem setelah draf disimpan, dari harga rate card aktif.</p>
      )}
      <OtherFieldErrors error={error} shown={[...shown, 'lines']} />
      {error && !anyShown ? <ErrorBanner message={describeClientError(error)} /> : null}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onCancel} disabled={busy}>
          Batal
        </button>
        <button type="submit" className={buttonClass.primary} disabled={busy || (loaded && !card)}>
          {busy ? 'Menyimpan…' : 'Simpan draf'}
        </button>
      </div>
    </form>
  );
}
