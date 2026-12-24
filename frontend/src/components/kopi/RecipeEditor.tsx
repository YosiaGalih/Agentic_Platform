'use client';

import { useId, useState } from 'react';

import { api } from '@/lib/api';
import {
  describeKopiError,
  formatPercent,
  formatQuantity,
  GROUP_RULE_LABELS,
  kopiUnitLabel,
  RECIPE_PURPOSE_LABELS,
  RECIPE_STATUS_LABELS,
  RECIPE_STATUS_TONES,
  recipeProblems,
} from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiBaseUnit, KopiItem, KopiRecipe, KopiRecipePurpose } from '@/lib/types';

import { buttonClass, Chip, ErrorBanner, inputClass, labelClass } from '../ui';
import { hasFieldErrors, KopiFieldErrors, kopiFieldText, TextField } from './fields';
import { OptionGroupEditor } from './OptionGroupEditor';
import { contentBody, contentOf, type DraftContent, EMPTY_CONTENT } from './recipeContent';

const MAX_LINES = 30;
const SHOWN = ['waste_percent', 'standard_yield', 'note'];

function unitOf(items: readonly KopiItem[], itemId: string): KopiBaseUnit | null {
  return items.find((item) => item.id === itemId)?.base_unit ?? null;
}

function signed(quantity: string, unit: string): string {
  const text = formatQuantity(quantity, unit);
  return quantity.trim().startsWith('-') ? text : `+${text}`;
}

/** The read-only view of a recipe version: lines, option groups and their changes. */
function RecipeView({ recipe, items }: { recipe: KopiRecipe; items: readonly KopiItem[] }) {
  return (
    <div className="space-y-3">
      <ul className="space-y-1 text-sm">
        {[...recipe.lines]
          .sort((a, b) => a.position - b.position)
          .map((line) => (
            <li key={line.item_id} className="flex justify-between gap-3 text-slate-200">
              <span>{visibleText(line.item_code)}</span>
              <span className="tabular-nums">{formatQuantity(line.quantity, unitOf(items, line.item_id) ?? '')}</span>
            </li>
          ))}
      </ul>
      {recipe.purpose === 'PRODUKSI' && recipe.standard_yield ? (
        <p className="text-sm text-slate-300">{`Hasil standar per batch: ${recipe.standard_yield}`}</p>
      ) : null}
      {recipe.purpose === 'PENJUALAN' ? <p className="text-xs text-slate-400">{`Susut: ${formatPercent(recipe.waste_percent)}`}</p> : null}
      {recipe.groups.map((group) => (
        <div key={group.id} className="rounded-md bg-slate-950/40 p-3 text-sm">
          <p className="font-medium text-slate-100">
            {`${visibleText(group.name)} (${visibleText(group.code)}) · ${GROUP_RULE_LABELS[group.rule]}`}
            {group.rule === 'TAMBAHAN' ? ` · maks. ${group.max_select}` : ''}
          </p>
          <ul className="mt-1 space-y-1 text-slate-300">
            {group.options.map((option) => (
              <li key={option.id}>
                {`${visibleText(option.code)} — ${visibleText(option.name)}${option.is_default ? ' (bawaan)' : ''}`}
                {option.deltas.length > 0
                  ? `: ${option.deltas.map((delta) => `${signed(delta.delta, unitOf(items, delta.item_id) ?? '')} ${visibleText(delta.item_code)}`).join(', ')}`
                  : ''}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {recipe.note ? <p className="whitespace-pre-wrap text-xs text-slate-400">{visibleText(recipe.note)}</p> : null}
    </div>
  );
}

/**
 * One recipe version. A DRAFT is edited as a whole and saved as one body (PUT with its version), then activated;
 * activation is where the API checks the recipe (409 RECIPE_INVALID lists every problem, shown in Indonesian).
 * An ACTIVE or RETIRED version never changes: "Buat versi baru" copies it into a new draft. `recipe` null starts
 * a first recipe, created by the first save at `createPath`. Without kopi.catalog.manage the view is read-only.
 */
export function RecipeEditor({
  recipe,
  items,
  canManage,
  createPath,
  purpose = 'PENJUALAN',
  outputUnit,
  onChanged,
}: {
  recipe: KopiRecipe | null;
  items: readonly KopiItem[];
  canManage: boolean;
  createPath: string;
  purpose?: KopiRecipePurpose;
  outputUnit?: KopiBaseUnit;
  onChanged: (recipe: KopiRecipe) => void;
}) {
  const [content, setContent] = useState<DraftContent>(() => (recipe ? contentOf(recipe) : EMPTY_CONTENT));
  const [dirty, setDirty] = useState(recipe === null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(undefined);
  const uid = useId();
  const kind = recipe?.purpose ?? purpose;
  const editable = canManage && (recipe === null || recipe.status === 'DRAFT');
  const usable = items.filter((item) => item.status === 'ACTIVE' && item.kind !== 'PRODUK_JADI');

  const edit = (change: Partial<DraftContent>) => {
    setContent((current) => ({ ...current, ...change }));
    setDirty(true);
  };

  async function run(action: () => Promise<KopiRecipe>) {
    setBusy(true);
    setError(undefined);
    try {
      const saved = await action();
      setDirty(false);
      onChanged(saved);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(() =>
      recipe
        ? api.put<KopiRecipe>(`/api/v1/kopi/recipes/${recipe.id}`, { ...contentBody(content, kind), expected_version: recipe.version })
        : api.post<KopiRecipe>(createPath, contentBody(content, kind)),
    );
  const activate = () => run(() => api.post<KopiRecipe>(`/api/v1/kopi/recipes/${recipe?.id ?? ''}/activate`, { expected_version: recipe?.version ?? 0 }));
  const newVersion = () => run(() => api.post<KopiRecipe>(createPath, contentBody(recipe ? contentOf(recipe) : EMPTY_CONTENT, kind)));

  const problems = recipeProblems(error);
  return (
    <div className="space-y-4" data-testid="kopi-recipe" data-recipe-id={recipe?.id ?? ''}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-white">{recipe ? `Versi ${recipe.version_number}` : 'Resep baru'}</span>
        <Chip tone={recipe ? RECIPE_STATUS_TONES[recipe.status] : 'warning'}>{recipe ? RECIPE_STATUS_LABELS[recipe.status] : 'Belum disimpan'}</Chip>
        <span className="text-xs text-slate-400">{RECIPE_PURPOSE_LABELS[kind]}</span>
      </div>
      {recipe && !editable ? <RecipeView recipe={recipe} items={items} /> : null}
      {editable ? (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-slate-200">{kind === 'PRODUKSI' ? 'Bahan per batch' : 'Bahan per produk'}</legend>
            {content.lines.map((line, index) => {
              const n = index + 1;
              const unit = unitOf(items, line.item_id);
              return (
                <div key={index} className="grid items-end gap-3 sm:grid-cols-[2fr_1fr_auto]" data-testid="kopi-recipe-line">
                  <div>
                    <label htmlFor={`${uid}-line-${index}-item`} className={labelClass}>{`Barang baris ${n}`}</label>
                    <select
                      id={`${uid}-line-${index}-item`}
                      className={inputClass}
                      value={line.item_id}
                      onChange={(event) => edit({ lines: content.lines.map((entry, at) => (at === index ? { ...entry, item_id: event.target.value } : entry)) })}
                    >
                      <option value="">Pilih barang…</option>
                      {usable.map((item) => (
                        <option key={item.id} value={item.id}>
                          {`${visibleText(item.code)} — ${visibleText(item.name)}`}
                        </option>
                      ))}
                    </select>
                    <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `lines.${index}.item_id`)}</p>
                  </div>
                  <div>
                    <label htmlFor={`${uid}-line-${index}-qty`} className={labelClass}>{`Jumlah baris ${n} (${unit ? kopiUnitLabel(unit) : 'satuan dasar'})`}</label>
                    <input
                      id={`${uid}-line-${index}-qty`}
                      className={inputClass}
                      value={line.quantity}
                      onChange={(event) => edit({ lines: content.lines.map((entry, at) => (at === index ? { ...entry, quantity: event.target.value } : entry)) })}
                    />
                    <p className="mt-1 text-xs text-rose-300">{kopiFieldText(error, `lines.${index}.quantity`)}</p>
                  </div>
                  <button type="button" className={buttonClass.ghost} onClick={() => edit({ lines: content.lines.filter((_, at) => at !== index) })}>
                    {`Hapus baris ${n}`}
                  </button>
                </div>
              );
            })}
            <button
              type="button"
              className={buttonClass.secondary}
              disabled={content.lines.length >= MAX_LINES}
              onClick={() => edit({ lines: [...content.lines, { item_id: '', quantity: '' }] })}
            >
              Tambah bahan
            </button>
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            {kind === 'PRODUKSI' ? (
              <TextField
                id={`${uid}-yield`}
                label={`Hasil standar per batch (${outputUnit ? kopiUnitLabel(outputUnit) : 'satuan dasar'})`}
                value={content.standard_yield}
                onChange={(value) => edit({ standard_yield: value })}
                error={kopiFieldText(error, 'standard_yield')}
              />
            ) : (
              <TextField
                id={`${uid}-waste`}
                label="Susut (%)"
                value={content.waste_percent}
                onChange={(value) => edit({ waste_percent: value })}
                error={kopiFieldText(error, 'waste_percent')}
                hint="0 sampai 50; menambah HPP, tidak mengurangi stok."
              />
            )}
            <TextField id={`${uid}-note`} label="Catatan (opsional)" value={content.note} onChange={(value) => edit({ note: value })} multiline rows={2} maxLength={500} error={kopiFieldText(error, 'note')} />
          </div>
          {kind === 'PENJUALAN' ? (
            <OptionGroupEditor groups={content.groups} items={usable} error={error} onChange={(groups) => edit({ groups })} />
          ) : null}
          <KopiFieldErrors error={error} shown={SHOWN} />
          <div className="flex flex-wrap justify-end gap-2">
            <button type="submit" className={buttonClass.secondary} disabled={busy || !dirty}>
              {busy ? 'Menyimpan…' : 'Simpan draf'}
            </button>
            {recipe ? (
              <button type="button" className={buttonClass.primary} disabled={busy || dirty} onClick={() => void activate()}>
                Aktifkan resep
              </button>
            ) : null}
          </div>
          {recipe && dirty ? <p className="text-right text-xs text-slate-400">Simpan draf dahulu sebelum mengaktifkan.</p> : null}
        </form>
      ) : null}
      {canManage && recipe && recipe.status !== 'DRAFT' ? (
        <div className="flex justify-end">
          <button type="button" className={buttonClass.secondary} disabled={busy} onClick={() => void newVersion()}>
            Buat versi baru
          </button>
        </div>
      ) : null}
      {error && !hasFieldErrors(error) ? <ErrorBanner message={describeKopiError(error)} /> : null}
      {problems.length > 0 ? (
        <ul className="list-disc space-y-1 pl-5 text-sm text-rose-200" data-testid="kopi-recipe-problems">
          {problems.map((problem, index) => (
            <li key={index}>{problem}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
