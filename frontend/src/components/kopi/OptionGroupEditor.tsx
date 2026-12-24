'use client';

import { useId } from 'react';

import { GROUP_RULE_LABELS, kopiUnitLabel } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiGroupRule, KopiItem } from '@/lib/types';

import { buttonClass, inputClass, labelClass } from '../ui';
import { kopiFieldText } from './fields';
import type { DraftGroup, DraftOption } from './recipeContent';

const RULES: readonly KopiGroupRule[] = ['PILIH_SATU', 'TAMBAHAN'];
const MAX_GROUPS = 8;
const MAX_OPTIONS = 12;
const MAX_SELECT = 10;

function unitOf(items: readonly KopiItem[], itemId: string): string {
  const item = items.find((entry) => entry.id === itemId);
  return item ? kopiUnitLabel(item.base_unit) : '';
}

function ItemSelect({ id, label, items, value, onChange }: { id: string; label: string; items: readonly KopiItem[]; value: string; onChange: (id: string) => void }) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {label}
      </label>
      <select id={id} className={inputClass} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">Pilih barang…</option>
        {items.map((item) => (
          <option key={item.id} value={item.id}>
            {`${visibleText(item.code)} — ${visibleText(item.name)}`}
          </option>
        ))}
      </select>
    </div>
  );
}

/**
 * The option groups of a sale recipe: "Pilih satu" groups (exactly one default, one choice) and "Tambahan"
 * groups (no default, up to the limit). Each option may change what the base recipe uses (a delta per item, in
 * the item's base unit). The rules are checked by the API when the draft is activated (409 RECIPE_INVALID).
 */
export function OptionGroupEditor({
  groups,
  items,
  error,
  onChange,
}: {
  groups: DraftGroup[];
  items: readonly KopiItem[];
  error: unknown;
  onChange: (groups: DraftGroup[]) => void;
}) {
  const uid = useId();
  const setGroup = (index: number, change: Partial<DraftGroup>) => onChange(groups.map((group, at) => (at === index ? { ...group, ...change } : group)));
  const setOption = (groupIndex: number, optionIndex: number, change: Partial<DraftOption>) =>
    setGroup(groupIndex, {
      options: (groups[groupIndex]?.options ?? []).map((option, at) => (at === optionIndex ? { ...option, ...change } : option)),
    });

  return (
    <div className="space-y-4" data-testid="kopi-option-groups">
      {groups.map((group, g) => {
        const n = g + 1;
        const where = `groups.${g}`;
        return (
          <fieldset key={g} className="space-y-3 rounded-lg border border-white/10 p-3">
            <legend className="px-1 text-sm font-medium text-slate-200">{`Grup ${n}`}</legend>
            <div className="grid gap-3 sm:grid-cols-4">
              <div>
                <label htmlFor={`${uid}-group-${g}-code`} className={labelClass}>{`Kode grup ${n}`}</label>
                <input id={`${uid}-group-${g}-code`} className={inputClass} value={group.code} maxLength={30} onChange={(event) => setGroup(g, { code: event.target.value.toUpperCase() })} />
                <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `${where}.code`)}</p>
              </div>
              <div>
                <label htmlFor={`${uid}-group-${g}-name`} className={labelClass}>{`Nama grup ${n}`}</label>
                <input id={`${uid}-group-${g}-name`} className={inputClass} value={group.name} maxLength={120} onChange={(event) => setGroup(g, { name: event.target.value })} />
                <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `${where}.name`)}</p>
              </div>
              <div>
                <label htmlFor={`${uid}-group-${g}-rule`} className={labelClass}>{`Aturan grup ${n}`}</label>
                <select
                  id={`${uid}-group-${g}-rule`}
                  className={inputClass}
                  value={group.rule}
                  onChange={(event) => {
                    const rule = event.target.value as KopiGroupRule;
                    setGroup(g, { rule, max_select: 1, options: group.options.map((option) => ({ ...option, is_default: false })) });
                  }}
                >
                  {RULES.map((rule) => (
                    <option key={rule} value={rule}>
                      {GROUP_RULE_LABELS[rule]}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor={`${uid}-group-${g}-max`} className={labelClass}>{`Batas pilihan grup ${n}`}</label>
                <select
                  id={`${uid}-group-${g}-max`}
                  className={inputClass}
                  value={group.max_select}
                  disabled={group.rule === 'PILIH_SATU'}
                  onChange={(event) => setGroup(g, { max_select: Number(event.target.value) })}
                >
                  {Array.from({ length: MAX_SELECT }, (_, index) => index + 1).map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <ul className="space-y-3">
              {group.options.map((option, o) => {
                const label = `${n}.${o + 1}`;
                const at = `${where}.options.${o}`;
                return (
                  <li key={o} className="space-y-2 rounded-md bg-slate-950/40 p-3" data-testid="kopi-option">
                    <div className="grid gap-3 sm:grid-cols-3">
                      <div>
                        <label htmlFor={`${uid}-opt-${g}-${o}-code`} className={labelClass}>{`Kode pilihan ${label}`}</label>
                        <input id={`${uid}-opt-${g}-${o}-code`} className={inputClass} value={option.code} maxLength={30} onChange={(event) => setOption(g, o, { code: event.target.value.toUpperCase() })} />
                        <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `${at}.code`)}</p>
                      </div>
                      <div>
                        <label htmlFor={`${uid}-opt-${g}-${o}-name`} className={labelClass}>{`Nama pilihan ${label}`}</label>
                        <input id={`${uid}-opt-${g}-${o}-name`} className={inputClass} value={option.name} maxLength={120} onChange={(event) => setOption(g, o, { name: event.target.value })} />
                      </div>
                      {group.rule === 'PILIH_SATU' ? (
                        <label className="flex items-center gap-2 pt-6 text-sm text-slate-200">
                          <input
                            type="radio"
                            name={`${uid}-default-${g}`}
                            checked={option.is_default}
                            onChange={() => setGroup(g, { options: group.options.map((entry, index) => ({ ...entry, is_default: index === o })) })}
                          />
                          {`Bawaan ${label}`}
                        </label>
                      ) : null}
                    </div>
                    {option.deltas.map((delta, d) => (
                      <div key={d} className="grid items-end gap-3 sm:grid-cols-[2fr_1fr_auto]">
                        <ItemSelect
                          id={`${uid}-delta-${g}-${o}-${d}-item`}
                          label={`Barang perubahan ${label}.${d + 1}`}
                          items={items}
                          value={delta.item_id}
                          onChange={(itemId) => setOption(g, o, { deltas: option.deltas.map((entry, index) => (index === d ? { ...entry, item_id: itemId } : entry)) })}
                        />
                        <div>
                          <label htmlFor={`${uid}-delta-${g}-${o}-${d}-value`} className={labelClass}>{`Perubahan ${label}.${d + 1} (${unitOf(items, delta.item_id) || 'satuan dasar'})`}</label>
                          <input
                            id={`${uid}-delta-${g}-${o}-${d}-value`}
                            className={inputClass}
                            value={delta.delta}
                            onChange={(event) => setOption(g, o, { deltas: option.deltas.map((entry, index) => (index === d ? { ...entry, delta: event.target.value } : entry)) })}
                          />
                        </div>
                        <button type="button" className={buttonClass.ghost} onClick={() => setOption(g, o, { deltas: option.deltas.filter((_, index) => index !== d) })}>
                          {`Hapus perubahan ${label}.${d + 1}`}
                        </button>
                      </div>
                    ))}
                    <div className="flex flex-wrap gap-2">
                      <button type="button" className={buttonClass.ghost} onClick={() => setOption(g, o, { deltas: [...option.deltas, { item_id: '', delta: '' }] })}>
                        {`Tambah perubahan bahan ${label}`}
                      </button>
                      <button type="button" className={buttonClass.ghost} onClick={() => setGroup(g, { options: group.options.filter((_, index) => index !== o) })}>
                        {`Hapus pilihan ${label}`}
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className={buttonClass.secondary}
                disabled={group.options.length >= MAX_OPTIONS}
                onClick={() => setGroup(g, { options: [...group.options, { code: '', name: '', is_default: group.rule === 'PILIH_SATU' && group.options.length === 0, deltas: [] }] })}
              >
                {`Tambah pilihan grup ${n}`}
              </button>
              <button type="button" className={buttonClass.ghost} onClick={() => onChange(groups.filter((_, index) => index !== g))}>
                {`Hapus grup ${n}`}
              </button>
            </div>
          </fieldset>
        );
      })}
      <button
        type="button"
        className={buttonClass.secondary}
        disabled={groups.length >= MAX_GROUPS}
        onClick={() => onChange([...groups, { code: '', name: '', rule: 'PILIH_SATU', max_select: 1, options: [] }])}
      >
        Tambah grup pilihan
      </button>
    </div>
  );
}
