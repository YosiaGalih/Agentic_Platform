'use client';

import { useState } from 'react';

import type { Asset } from '@/lib/types';

/**
 * Form state that survives newer copies of the asset. The detail page polls an asset being scanned, and
 * saving one panel bumps the asset's version, so a form must not start over (and lose what the user
 * typed) whenever a newer copy arrives. `merge` carries the input over to the newer copy when that hides
 * nothing someone else changed; otherwise the form keeps the copy it started from and reports `stale`
 * until the user resets to, or accepts, the newer one. Requests send `base.version`, so the API refuses
 * a change made against an outdated copy.
 */
export function useAssetForm<V>(
  asset: Asset,
  valuesOf: (asset: Asset) => V,
  merge: (base: Asset, values: V, newer: Asset) => V | null,
) {
  const [base, setBase] = useState(asset);
  const [values, setValues] = useState(() => valuesOf(asset));
  let current = base;
  let currentValues = values;
  if (asset.version > base.version) {
    const merged = merge(base, values, asset);
    if (merged !== null) {
      // Adjusting state while rendering: React re-renders right away, before anything is shown.
      setBase(asset);
      setValues(merged);
      current = asset;
      currentValues = merged;
    }
  }
  return {
    /** The copy of the asset the input applies to. */
    base: current,
    values: currentValues,
    setValues,
    /** A newer copy changed what the input depends on; saving waits until the user resets or accepts. */
    stale: asset.version > current.version,
    /** Starts again from `to`, dropping the input. */
    reset(to: Asset) {
      setBase(to);
      setValues(valuesOf(to));
    },
    /** Keeps the input for `to`, once the user has seen what changed. */
    accept(to: Asset) {
      setBase(to);
    },
  };
}
