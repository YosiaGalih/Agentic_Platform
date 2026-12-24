import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

import { unmatchedRequests } from './fixtures';

afterEach(() => {
  cleanup();
  const unmatched = unmatchedRequests.splice(0);
  if (unmatched.length > 0) {
    throw new Error(`Requests no route matched: ${unmatched.join(', ')}`);
  }
});
