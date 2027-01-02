import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

import { unmatchedRequests } from './fixtures';

// The top bar asks for the router on every page. A test that looks at where a page goes mocks this itself.
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(''),
}));

afterEach(() => {
  cleanup();
  const unmatched = unmatchedRequests.splice(0);
  if (unmatched.length > 0) {
    throw new Error(`Requests no route matched: ${unmatched.join(', ')}`);
  }
});
