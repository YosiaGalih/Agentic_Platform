'use client';

import { formatQuantity, formatValue } from '@/lib/kopiFormat';
import { visibleText } from '@/lib/safeText';
import type { KopiMenuProduct } from '@/lib/types';

import { EmptyState } from '../ui';

/**
 * The products sold on the chosen channel, one large button each for a tablet. The price on a button is the
 * channel's price list as the API gives it; a product the API cannot sell now (no active recipe, no price) is
 * shown disabled.
 */
export function ProductGrid({ products, onPick, disabled = false }: { products: readonly KopiMenuProduct[]; onPick: (product: KopiMenuProduct) => void; disabled?: boolean }) {
  if (products.length === 0) {
    return <EmptyState>Belum ada produk yang dijual di kanal ini.</EmptyState>;
  }
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4" data-testid="kopi-product-grid">
      {products.map((product) => (
        <button
          key={product.id}
          type="button"
          className="flex min-h-20 flex-col items-start justify-between rounded-lg border border-white/10 bg-white/5 p-3 text-left text-sm text-white hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-40"
          disabled={disabled || !product.sellable}
          onClick={() => onPick(product)}
        >
          <span className="font-medium">{visibleText(product.name)}</span>
          <span className="text-xs text-slate-300">
            {product.sellable ? formatValue(product.unit_price) : 'Belum dijual'}
            {product.kind === 'STOK' && product.on_hand !== null ? ` · stok ${formatQuantity(product.on_hand, 'PCS')}` : ''}
          </span>
        </button>
      ))}
    </div>
  );
}
