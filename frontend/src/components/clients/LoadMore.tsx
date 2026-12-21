'use client';

import { describeClientError } from '@/lib/clientFormat';

import { buttonClass, ErrorBanner } from '../ui';

export interface MoreOfList {
  nextCursor: string | null;
  loadingMore: boolean;
  loadMoreError: unknown;
  loadMore: () => Promise<void>;
}

/** The next page of a list (limit 50), with the error of that page shown where it was asked for. */
export function LoadMore({ list }: { list: MoreOfList }) {
  if (!list.nextCursor && !list.loadMoreError) {
    return null;
  }
  return (
    <div className="mt-3 space-y-2">
      {list.loadMoreError ? <ErrorBanner message={describeClientError(list.loadMoreError)} /> : null}
      {list.nextCursor ? (
        <div className="flex justify-center">
          <button type="button" className={buttonClass.secondary} onClick={() => void list.loadMore()} disabled={list.loadingMore}>
            {list.loadingMore ? 'Memuat…' : 'Muat lebih banyak'}
          </button>
        </div>
      ) : null}
    </div>
  );
}
