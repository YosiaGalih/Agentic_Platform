import type { KopiGroupRule, KopiRecipe, KopiRecipeContent, KopiRecipePurpose } from '@/lib/types';

/** One recipe's content as the editor holds it: every field a string as typed, sent as typed. */
export interface DraftDelta {
  item_id: string;
  delta: string;
}
export interface DraftOption {
  code: string;
  name: string;
  is_default: boolean;
  deltas: DraftDelta[];
}
export interface DraftGroup {
  code: string;
  name: string;
  rule: KopiGroupRule;
  max_select: number;
  options: DraftOption[];
}
export interface DraftContent {
  lines: { item_id: string; quantity: string }[];
  groups: DraftGroup[];
  waste_percent: string;
  standard_yield: string;
  note: string;
}

export const EMPTY_CONTENT: DraftContent = { lines: [], groups: [], waste_percent: '0', standard_yield: '', note: '' };

/** The content of a stored recipe, ready to edit or to copy into a new version. */
export function contentOf(recipe: KopiRecipe): DraftContent {
  return {
    lines: [...recipe.lines].sort((a, b) => a.position - b.position).map((line) => ({ item_id: line.item_id, quantity: line.quantity })),
    groups: [...recipe.groups]
      .sort((a, b) => a.position - b.position)
      .map((group) => ({
        code: group.code,
        name: group.name,
        rule: group.rule,
        max_select: group.max_select,
        options: [...group.options]
          .sort((a, b) => a.position - b.position)
          .map((option) => ({
            code: option.code,
            name: option.name,
            is_default: option.is_default,
            deltas: option.deltas.map((delta) => ({ item_id: delta.item_id, delta: delta.delta })),
          })),
      })),
    waste_percent: recipe.waste_percent,
    standard_yield: recipe.standard_yield ?? '',
    note: recipe.note ?? '',
  };
}

/**
 * The API body (RecipeContentIn) for `content`. A sale recipe sends no standard yield; a production recipe
 * sends no option groups and its yield (the API requires one and refuses option groups).
 */
export function contentBody(content: DraftContent, purpose: KopiRecipePurpose): KopiRecipeContent {
  const note = content.note.trim() === '' ? null : content.note;
  const lines = content.lines.map((line) => ({ item_id: line.item_id, quantity: line.quantity }));
  if (purpose === 'PRODUKSI') {
    return { lines, groups: [], waste_percent: content.waste_percent, standard_yield: content.standard_yield, note };
  }
  return {
    lines,
    groups: content.groups.map((group) => ({
      code: group.code,
      name: group.name,
      rule: group.rule,
      max_select: group.rule === 'PILIH_SATU' ? 1 : group.max_select,
      options: group.options.map((option) => ({
        code: option.code,
        name: option.name,
        is_default: group.rule === 'PILIH_SATU' ? option.is_default : false,
        deltas: option.deltas.map((delta) => ({ item_id: delta.item_id, delta: delta.delta })),
      })),
    })),
    waste_percent: content.waste_percent,
    note,
  };
}
