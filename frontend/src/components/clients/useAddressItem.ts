'use client';

import { useSearchParams } from 'next/navigation';
import { useCallback, useState } from 'react';

import { useApiResource } from '@/lib/hooks';
import { isUuid } from '@/lib/safeText';

/** Writes `param=<id>` into the address (or removes it) without a navigation. */
export function rememberInAddress(param: string, id: string | null): void {
  const url = new URL(window.location.href);
  url.searchParams.delete(param);
  if (id) {
    url.searchParams.set(param, id);
  }
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

/**
 * The item a step-up dialog acts on, kept in the address (`?verify=<id>`) so the MFA sign-in returns to the
 * open dialog. The item comes from the loaded list, or from `path(id)` once the list is loaded without it.
 */
export function useAddressItem<T extends { id: string }>(
  param: string,
  items: readonly T[],
  listLoading: boolean,
  path: (id: string) => string,
): { item: T | null; open: (item: T | null) => void } {
  const searchParams = useSearchParams();
  const [id, setId] = useState<string | null>(() => {
    const value = searchParams.get(param);
    return value && isUuid(value) ? value : null;
  });
  const [chosen, setChosen] = useState<T | null>(null);
  const listed = id ? (items.find((item) => item.id === id) ?? (chosen?.id === id ? chosen : undefined)) : undefined;
  const fetched = useApiResource<T>(id && !listed && !listLoading ? path(id) : null);
  const open = useCallback(
    (item: T | null) => {
      setChosen(item);
      setId(item?.id ?? null);
      rememberInAddress(param, item?.id ?? null);
    },
    [param],
  );
  return { item: id ? (listed ?? fetched.data ?? null) : null, open };
}
