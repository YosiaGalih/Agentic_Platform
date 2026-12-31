'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';

import { SEARCH_PATH, searchPath } from '@/lib/searchFormat';

import { buttonClass, cx } from '../ui';
import { SEARCH_NAME, SearchForm } from './SearchForm';

function Lens() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <circle cx="8.5" cy="8.5" r="5.5" />
      <path d="m13 13 4.5 4.5" />
    </svg>
  );
}

/** The question in the top bar; a phone has room for its door only. The page has a box of its own. */
export function SearchBox() {
  const router = useRouter();
  if (usePathname() === SEARCH_PATH) {
    return null;
  }
  return (
    <>
      <div className="hidden w-56 xl:block">
        <SearchForm id="office-search" asked="" onAsk={(asked) => router.push(searchPath(asked))} compact />
      </div>
      <Link href={SEARCH_PATH} aria-label={SEARCH_NAME} title={SEARCH_NAME} className={cx(buttonClass.secondary, 'xl:hidden')}>
        <Lens />
      </Link>
    </>
  );
}
