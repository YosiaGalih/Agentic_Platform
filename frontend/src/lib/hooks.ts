'use client';

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';

import { ApiError, apiFetch, buildUrl, type QueryValue } from './api';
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

/** Cursor-paginated GET list with "load more", reload, optimistic prepend and in-place updates. */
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

  /** Puts `item` first, unless an item `isSame` finds is already loaded (e.g. a reload brought it in). */
  const prepend = useCallback((item: T, isSame?: (loaded: T) => boolean) => {
    setState((previous) =>
      isSame && previous.items.some(isSame) ? previous : { ...previous, items: [item, ...previous.items] },
    );
  }, []);

  /**
   * Puts `item` last (a list in oldest-first order) once every page is loaded; until then the next pages
   * bring it in.
   */
  const append = useCallback((item: T) => {
    setState((previous) => (previous.nextCursor ? previous : { ...previous, items: [...previous.items, item] }));
  }, []);

  /** Replaces loaded items in place (e.g. with a fresher copy); returning null removes the item. */
  const update = useCallback((mapper: (item: T) => T | null) => {
    setState((previous) => ({
      ...previous,
      items: previous.items.map(mapper).filter((item): item is T => item !== null),
    }));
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
    append,
    update,
    reload,
  };
}

interface PolledState<T> {
  url: string | null;
  data?: T;
  error?: unknown;
  updatedAt?: number;
}

/** A refusal that asking again will not change (bad request, signed out, forbidden, not found). */
function isFinalRefusal(error: unknown): boolean {
  return error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408 && error.status !== 429;
}

/**
 * Loads a GET resource and refreshes it every `intervalMs` while the tab is visible (and right away when
 * the tab becomes visible again). A refresh is skipped while the previous request is still running, so a
 * slow API still gets to answer. The last good data stays on screen when a refresh fails; `error` then
 * reports the failure and `updatedAt` still tells when the data was last confirmed by the server.
 * Polling stops when the first load is refused for good (e.g. 404), and once `keepPollingWhile` says
 * nothing will change any more (e.g. a finished run) without dropping the data; `reload` still refreshes
 * on demand.
 */
export function usePolledResource<T>(
  path: string | null,
  query: Record<string, QueryValue> | undefined,
  intervalMs: number,
  options: { keepPollingWhile?: (data: T) => boolean } = {},
) {
  const url = path ? buildUrl(path, query) : null;
  const [tick, setTick] = useState(0);
  const [state, setState] = useState<PolledState<T>>({ url: null });
  const inFlight = useRef(false);
  const current = state.url === url ? state : undefined;
  const loaded = current?.data;
  const refused = loaded === undefined && isFinalRefusal(current?.error);
  const active = !refused && (loaded === undefined || !options.keepPollingWhile || options.keepPollingWhile(loaded));

  useEffect(() => {
    if (!url) {
      return;
    }
    const controller = new AbortController();
    inFlight.current = true;
    apiFetch<T>(url, { signal: controller.signal })
      .then((data) => setState({ url, data, updatedAt: Date.now() }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setState((previous) => (previous.url === url ? { ...previous, error } : { url, error }));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          inFlight.current = false;
        }
      });
    return () => {
      controller.abort();
      inFlight.current = false;
    };
  }, [url, tick]);

  useEffect(() => {
    if (!url || !active || intervalMs <= 0) {
      return;
    }
    const refreshIfVisible = () => {
      if (document.visibilityState === 'visible' && !inFlight.current) {
        setTick((value) => value + 1);
      }
    };
    const timer = window.setInterval(refreshIfVisible, intervalMs);
    document.addEventListener('visibilitychange', refreshIfVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refreshIfVisible);
    };
  }, [url, active, intervalMs]);

  // A reload on demand replaces a request still running: its answer may predate what the user just did.
  const reload = useCallback(() => setTick((value) => value + 1), []);
  return {
    data: current?.data,
    error: current?.error,
    loading: url !== null && current === undefined,
    updatedAt: current?.updatedAt,
    reload,
  };
}

/**
 * After a failed submit, moves focus to the first field marked invalid, so a screen reader reads the
 * field and its error (the field's `aria-describedby`) instead of nothing.
 */
export function useFocusFirstInvalid(form: RefObject<HTMLFormElement | null>, error: unknown) {
  useEffect(() => {
    if (error) {
      form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    }
  }, [form, error]);
}
