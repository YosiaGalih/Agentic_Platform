'use client';

import { useCallback, useEffect, useState } from 'react';

import { apiFetch, buildUrl, type QueryValue } from './api';
import type { Page } from './types';

interface ResourceResult<T> {
  key: string | null;
  data?: T;
  error?: unknown;
}

/**
 * Loads a GET resource. Pass `path = null` to skip the request (e.g. when the
 * user lacks the permission). `loading` is derived from whether the result
 * belongs to the current request, so no state is set synchronously in effects.
 * With `keepPreviousData`, the last successful data stays available while a
 * reload of the same view is in flight (avoids unmounting the list).
 */
export function useApiResource<T>(
  path: string | null,
  query?: Record<string, QueryValue>,
  options: { keepPreviousData?: boolean } = {},
) {
  const url = path ? buildUrl(path, query) : null;
  const [version, setVersion] = useState(0);
  const [result, setResult] = useState<ResourceResult<T>>({ key: null });
  const requestKey = url ? `${url}#${version}` : null;

  useEffect(() => {
    if (!url || !requestKey) {
      return;
    }
    const controller = new AbortController();
    apiFetch<T>(url, { signal: controller.signal })
      .then((data) => setResult({ key: requestKey, data }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({ key: requestKey, error });
        }
      });
    return () => controller.abort();
  }, [url, requestKey]);

  const current = result.key === requestKey ? result : undefined;
  const reload = useCallback(() => setVersion((value) => value + 1), []);
  const data = current ? current.data : options.keepPreviousData && requestKey !== null ? result.data : undefined;
  return {
    data,
    error: current?.error,
    loading: requestKey !== null && current === undefined,
    reload,
  };
}

interface ListState<T> {
  key: string | null;
  items: T[];
  nextCursor: string | null;
  error?: unknown;
}

/** Cursor-paginated GET list with "load more", reload and optimistic prepend. */
export function usePaginatedList<T>(path: string | null, query: Record<string, QueryValue>) {
  const url = path ? buildUrl(path, query) : null;
  const [version, setVersion] = useState(0);
  const [state, setState] = useState<ListState<T>>({ key: null, items: [], nextCursor: null });
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState<unknown>(undefined);
  const requestKey = url ? `${url}#${version}` : null;

  useEffect(() => {
    if (!url || !requestKey) {
      return;
    }
    const controller = new AbortController();
    apiFetch<Page<T>>(url, { signal: controller.signal })
      .then((page) => setState({ key: requestKey, items: page.items, nextCursor: page.next_cursor }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setState({ key: requestKey, items: [], nextCursor: null, error });
        }
      });
    return () => controller.abort();
  }, [url, requestKey]);

  const isCurrent = state.key === requestKey;

  const loadMore = useCallback(async () => {
    if (!path || !state.nextCursor) {
      return;
    }
    setLoadingMore(true);
    setLoadMoreError(undefined);
    try {
      const page = await apiFetch<Page<T>>(path, { query: { ...query, cursor: state.nextCursor } });
      setState((previous) => ({
        ...previous,
        items: [...previous.items, ...page.items],
        nextCursor: page.next_cursor,
      }));
    } catch (error) {
      setLoadMoreError(error);
    } finally {
      setLoadingMore(false);
    }
  }, [path, query, state.nextCursor]);

  const prepend = useCallback((item: T) => {
    setState((previous) => ({ ...previous, items: [item, ...previous.items] }));
  }, []);

  const reload = useCallback(() => setVersion((value) => value + 1), []);

  return {
    items: isCurrent ? state.items : [],
    nextCursor: isCurrent ? state.nextCursor : null,
    error: isCurrent ? state.error : undefined,
    loading: requestKey !== null && !isCurrent,
    loadingMore,
    loadMoreError,
    loadMore,
    prepend,
    reload,
  };
}
