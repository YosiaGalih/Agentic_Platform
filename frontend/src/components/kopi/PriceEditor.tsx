'use client';

import { useId, useState } from 'react';

import { api, ApiError } from '@/lib/api';
import { parseRupiahInput } from '@/lib/clientFormat';
import { describeKopiError, formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiChannel, KopiPrice, KopiProduct, KopiRecipe } from '@/lib/types';

import { buttonClass, ErrorBanner } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, TextField } from './fields';

/** The option codes of the product's ACTIVE and DRAFT recipes, active first, each once (the API knows these). */
export function optionCodes(recipes: readonly KopiRecipe[]): string[] {
  const ordered = [...recipes.filter((recipe) => recipe.status === 'ACTIVE'), ...recipes.filter((recipe) => recipe.status === 'DRAFT')];
  const codes: string[] = [];
  for (const recipe of ordered) {
    for (const group of [...recipe.groups].sort((a, b) => a.position - b.position)) {
      for (const option of [...group.options].sort((a, b) => a.position - b.position)) {
        if (!codes.includes(option.code)) {
          codes.push(option.code);
        }
      }
    }
  }
  return codes;
}

const FORMAT_ERROR = 'Tulis angka rupiah utuh, mis. 22000 atau 22.000.';

/**
 * Publishes a new price version for a product: the base price, an optional price per channel, and the add-on of
 * each option code of its active and draft recipes (0 when an option costs nothing extra). Amounts are whole
 * rupiah typed as text and sent as digit strings; nothing is computed here. Orders already taken keep their price.
 */
export function PriceEditor({
  product,
  recipes,
  channels,
  current,
  onPublished,
}: {
  product: KopiProduct;
  recipes: readonly KopiRecipe[];
  channels: readonly KopiChannel[];
  current: KopiPrice | null;
  onPublished: (price: KopiPrice) => void;
}) {
  const codes = optionCodes(recipes);
  const [base, setBase] = useState(current?.base_price ?? '');
  const [channelPrices, setChannelPrices] = useState<Record<string, string>>(() =>
    Object.fromEntries(channels.map((channel) => [channel.id, current?.channel_prices.find((entry) => entry.channel_id === channel.id)?.price ?? ''])),
  );
  const [addOns, setAddOns] = useState<Record<string, string>>(() =>
    Object.fromEntries(codes.map((code) => [code, current?.option_add_ons.find((entry) => entry.option_code === code)?.add_on ?? '0'])),
  );
  const [local, setLocal] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const baseId = useId();

  async function submit() {
    const refused: Record<string, string> = {};
    const read = (key: string, text: string, required: boolean): string | null => {
      const digits = parseRupiahInput(text);
      if (digits === null || (required && digits === '')) {
        refused[key] = FORMAT_ERROR;
        return null;
      }
      return digits;
    };
    const basePrice = read('base', base, true);
    const channelBody = channels.flatMap((channel) => {
      const digits = read(`channel:${channel.id}`, channelPrices[channel.id] ?? '', false);
      return digits ? [{ channel_id: channel.id, price: digits }] : [];
    });
    const addOnBody = codes.map((code) => ({ option_code: code, add_on: read(`addon:${code}`, addOns[code] ?? '0', false) || '0' }));
    setLocal(refused);
    if (Object.keys(refused).length > 0 || basePrice === null) {
      return;
    }
    setBusy(true);
    setError(undefined);
    try {
      const body = { base_price: basePrice, channel_prices: channelBody, option_add_ons: addOnBody };
      onPublished(await api.post<KopiPrice>(`/api/v1/kopi/products/${product.id}/prices`, body));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3"
      data-testid="kopi-price-editor"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField
          id={baseId}
          label="Harga dasar (Rp)"
          value={base}
          onChange={setBase}
          inputMode="numeric"
          required
          error={local.base ?? kopiFieldText(error, 'base_price')}
          hint={base ? `= ${formatValue(parseRupiahInput(base) ?? base)}` : undefined}
        />
        {channels.map((channel, index) => (
          <TextField
            key={channel.id}
            id={`${baseId}-channel-${index}`}
            label={`Harga ${visibleText(channel.name)} (Rp, opsional)`}
            value={channelPrices[channel.id] ?? ''}
            onChange={(value) => setChannelPrices((prices) => ({ ...prices, [channel.id]: value }))}
            inputMode="numeric"
            error={local[`channel:${channel.id}`] ?? kopiFieldText(error, `channel_prices.${index}.price`)}
            hint="Kosongkan untuk memakai harga dasar."
          />
        ))}
      </div>
      {codes.length > 0 ? (
        <fieldset className="grid gap-3 sm:grid-cols-3">
          <legend className="mb-2 text-sm font-medium text-slate-200">Tambahan harga per pilihan</legend>
          {codes.map((code, index) => (
            <TextField
              key={code}
              id={`${baseId}-addon-${index}`}
              label={`Tambahan ${visibleText(code)} (Rp)`}
              value={addOns[code] ?? '0'}
              onChange={(value) => setAddOns((current) => ({ ...current, [code]: value }))}
              inputMode="numeric"
              error={local[`addon:${code}`] ?? kopiFieldText(error, `option_add_ons.${index}.add_on`)}
            />
          ))}
        </fieldset>
      ) : null}
      <p className="text-xs text-slate-400">Harga baru berlaku untuk pesanan berikutnya; pesanan yang sudah ada tetap memakai harganya.</p>
      <KopiFieldErrors error={error} shown={['base_price']} />
      {error && !(error instanceof ApiError && hasFieldErrors(error)) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      <div className="flex justify-end">
        <button type="submit" className={buttonClass.primary} disabled={busy}>
          {busy ? 'Menerbitkan…' : 'Terbitkan harga'}
        </button>
      </div>
    </form>
  );
}
