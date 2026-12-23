import type { KopiDiscountKind, KopiMenuProduct } from './types';

/**
 * The cashier's cart: what was ordered, never a price (docs/phase-5/DESIGN.md section 12). Every amount on the
 * screen comes from the API's draft order, which prices this content again on each change.
 *
 * A line is a product, its chosen options (kept sorted, so the same choice in another order is the same line)
 * and a whole quantity between 1 and 999; adding a product with the same options again adds one to that line.
 */
export interface CartLine {
  productId: string;
  optionIds: string[];
  quantity: number;
}

export type Cart = readonly CartLine[];

export const MAX_QUANTITY = 999;
/** The API takes at most 50 lines per order. */
export const MAX_LINES = 50;

function sameChoice(line: CartLine, productId: string, optionIds: readonly string[]): boolean {
  return (
    line.productId === productId &&
    line.optionIds.length === optionIds.length &&
    line.optionIds.every((id, index) => id === optionIds[index])
  );
}

/** The options a product starts with: the default of each single-choice group, no add-on. */
export function defaultOptionIds(product: KopiMenuProduct): string[] {
  return product.groups
    .filter((group) => group.rule === 'PILIH_SATU')
    .flatMap((group) => group.options.filter((option) => option.is_default).map((option) => option.id))
    .sort();
}

export function addLine(cart: Cart, product: Pick<KopiMenuProduct, 'id'>, optionIds: readonly string[]): Cart {
  const sorted = [...optionIds].sort();
  const index = cart.findIndex((line) => sameChoice(line, product.id, sorted));
  if (index >= 0) {
    return changeQuantity(cart, index, 1);
  }
  if (cart.length >= MAX_LINES) {
    return cart;
  }
  return [...cart, { productId: product.id, optionIds: sorted, quantity: 1 }];
}

/** One more or one less of a line; below 1 the line goes, above 999 nothing changes. */
export function changeQuantity(cart: Cart, index: number, step: 1 | -1): Cart {
  const line = cart[index];
  if (!line) {
    return cart;
  }
  const quantity = line.quantity + step;
  if (quantity < 1) {
    return cart.filter((_, position) => position !== index);
  }
  if (quantity > MAX_QUANTITY) {
    return cart;
  }
  return cart.map((entry, position) => (position === index ? { ...entry, quantity } : entry));
}

export interface CartDiscount {
  kind: KopiDiscountKind;
  value: string;
}

export interface OrderContent {
  channel_id: string;
  lines: { product_id: string; quantity: number; option_ids: string[] }[];
  discount: CartDiscount;
}

/** The body the order endpoints take for this cart (customer and note are added by the screen). */
export function toOrderInput(cart: Cart, channelId: string, discount: CartDiscount): OrderContent {
  return {
    channel_id: channelId,
    lines: cart.map((line) => ({ product_id: line.productId, quantity: line.quantity, option_ids: [...line.optionIds] })),
    discount: { kind: discount.kind, value: discount.value },
  };
}

/**
 * The lines the menu still sells as they were chosen: a product gone from the menu or no longer sellable, or an
 * option it no longer offers, takes its line out (the API would refuse the whole cart for it).
 */
export function linesOnMenu(cart: Cart, products: readonly KopiMenuProduct[]): Cart {
  const known = new Map(products.map((product) => [product.id, product]));
  return cart.filter((line) => {
    const product = known.get(line.productId);
    if (!product?.sellable) {
      return false;
    }
    const offered = new Set(product.groups.flatMap((group) => group.options.map((option) => option.id)));
    return line.optionIds.every((id) => offered.has(id));
  });
}

/** The cart a stored draft holds, so a reloaded cashier screen carries on with it. */
export function cartFromOrder(
  lines: readonly { product_id: string; quantity: number; options: readonly { option_id: string }[] }[],
): Cart {
  return lines.map((line) => ({
    productId: line.product_id,
    optionIds: line.options.map((option) => option.option_id).sort(),
    quantity: line.quantity,
  }));
}
