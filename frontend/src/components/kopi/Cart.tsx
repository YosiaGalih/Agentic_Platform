'use client';

import type { Cart as CartLines } from '@/lib/kopiCart';
import { formatValue, orderLineLabel } from '@/lib/kopiFormat';
import type { KopiMenuProduct, KopiOrderLine } from '@/lib/types';

import { buttonClass, EmptyState } from '../ui';

/** The cart line's name from the menu: the product and its chosen options, as text. */
export function cartLineLabel(products: readonly KopiMenuProduct[], line: CartLines[number]): string {
  const product = products.find((entry) => entry.id === line.productId);
  const options = (product?.groups ?? []).flatMap((group) => group.options).filter((option) => line.optionIds.includes(option.id));
  return orderLineLabel({
    quantity: line.quantity,
    product_name: product?.name ?? null,
    product_code: product?.code ?? 'Produk',
    options: options.map((option) => ({ option_name: option.name, option_code: option.code })),
  });
}

/** The API's priced line for a cart line: the same product with the same options. */
function pricedLine(priced: readonly KopiOrderLine[], line: CartLines[number]): KopiOrderLine | undefined {
  return priced.find((entry) => {
    const ids = entry.options.map((option) => option.option_id).sort();
    return entry.product_id === line.productId && ids.length === line.optionIds.length && ids.every((id, index) => id === line.optionIds[index]);
  });
}

/**
 * The lines of the order being taken, with [−] and [+]. The amount beside a line is the API's line total once
 * the API has priced the cart as it stands (`priced`), else an ellipsis while it is being priced again.
 */
export function Cart({
  cart,
  products,
  priced,
  onStep,
  disabled = false,
}: {
  cart: CartLines;
  products: readonly KopiMenuProduct[];
  priced: readonly KopiOrderLine[] | null;
  onStep: (index: number, step: 1 | -1) => void;
  disabled?: boolean;
}) {
  if (cart.length === 0) {
    return <EmptyState>Ketuk produk untuk menambah pesanan.</EmptyState>;
  }
  return (
    <ul className="divide-y divide-white/5" data-testid="kopi-cart">
      {cart.map((line, index) => {
        const label = cartLineLabel(products, line);
        const amount = priced ? pricedLine(priced, line)?.line_total : undefined;
        return (
          <li key={`${line.productId}:${line.optionIds.join(',')}`} className="flex items-center justify-between gap-3 py-2 text-sm" data-testid="kopi-cart-line">
            <span className="text-white">{label}</span>
            <span className="flex items-center gap-2">
              <span className="tabular-nums text-slate-200">{amount ? formatValue(amount) : '\u2026'}</span>
              <button type="button" className={buttonClass.secondary} aria-label={`Kurangi ${label}`} disabled={disabled} onClick={() => onStep(index, -1)}>
                {'\u2212'}
              </button>
              <button type="button" className={buttonClass.secondary} aria-label={`Tambah ${label}`} disabled={disabled} onClick={() => onStep(index, 1)}>
                +
              </button>
            </span>
          </li>
        );
      })}
    </ul>
  );
}
