'use client';

import { useId, useState } from 'react';

import { defaultOptionIds } from '@/lib/kopiCart';
import { formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiMenuOption, KopiMenuProduct } from '@/lib/types';

import { buttonClass } from '../ui';

function optionLabel(option: KopiMenuOption): string {
  const addOn = option.add_on && option.add_on !== '0' ? ` +${formatValue(option.add_on)}` : '';
  return `${visibleText(option.name)}${addOn}`;
}

/**
 * The options of one product: a choice per single-choice group (its default already chosen) and up to
 * `max_select` add-ons, so the usual order stays two taps (DESIGN section 12). Prices beside the options are the
 * channel's add-ons; the API prices the line again.
 */
export function OptionPanel({ product, onAdd, onClose }: { product: KopiMenuProduct; onAdd: (optionIds: string[]) => void; onClose: () => void }) {
  const [chosen, setChosen] = useState<string[]>(() => defaultOptionIds(product));
  const name = useId();

  function pickOne(groupIds: readonly string[], id: string) {
    setChosen((current) => [...current.filter((entry) => !groupIds.includes(entry)), id]);
  }

  function toggle(id: string) {
    setChosen((current) => (current.includes(id) ? current.filter((entry) => entry !== id) : [...current, id]));
  }

  return (
    <div className="space-y-3 rounded-lg border border-violet-400/30 bg-violet-500/5 p-4" data-testid="kopi-option-panel">
      <h3 className="text-sm font-semibold text-white">{visibleText(product.name)}</h3>
      {product.groups.map((group, index) => {
        const ids = group.options.map((option) => option.id);
        const taken = chosen.filter((id) => ids.includes(id)).length;
        return (
          <fieldset key={group.code} className="space-y-1">
            <legend className="text-xs font-medium uppercase tracking-wide text-slate-400">
              {group.rule === 'TAMBAHAN' ? `${visibleText(group.name)} (maks. ${group.max_select})` : visibleText(group.name)}
            </legend>
            <div className="flex flex-wrap gap-3">
              {group.options.map((option) => {
                const checked = chosen.includes(option.id);
                return (
                  <label key={option.id} className="flex items-center gap-2 text-sm text-slate-100">
                    {group.rule === 'PILIH_SATU' ? (
                      <input type="radio" name={`${name}-${index}`} checked={checked} onChange={() => pickOne(ids, option.id)} />
                    ) : (
                      <input type="checkbox" checked={checked} disabled={!checked && taken >= group.max_select} onChange={() => toggle(option.id)} />
                    )}
                    {optionLabel(option)}
                  </label>
                );
              })}
            </div>
          </fieldset>
        );
      })}
      <div className="flex justify-end gap-2">
        <button type="button" className={buttonClass.secondary} onClick={onClose}>
          Tutup
        </button>
        <button type="button" className={buttonClass.primary} onClick={() => onAdd(chosen)}>
          Tambah ke pesanan
        </button>
      </div>
    </div>
  );
}
