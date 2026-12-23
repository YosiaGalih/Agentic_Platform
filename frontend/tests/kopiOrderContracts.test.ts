import { describe, expect, it } from 'vitest';

import {
  confirmedOrderFixture,
  customerFixture,
  menuFixture,
  orderFixture,
  paidOrderFixture,
  paymentFixture,
  refundFixture,
  refundListBody,
} from './kopiFixtures';
import { schemaErrors } from './openapiSchema';

/**
 * The milestone 2 fixtures and list bodies are what the kasir, order and refund tests feed the screens; each must
 * be a body the API can send, or the screens pass their tests and break on the real API (the refund list is
 * `{refunds: [...]}`, not `{items: [...]}`).
 */
describe('milestone 2 fixtures follow the API contract', () => {
  it.each([
    ['OrderOut', orderFixture()],
    ['OrderOut', confirmedOrderFixture()],
    ['OrderOut', paidOrderFixture()],
    ['MenuOut', menuFixture()],
    ['KopiPaymentOut', paymentFixture()],
    ['CustomerOut', customerFixture()],
    ['KopiRefundOut', refundFixture()],
    ['KopiRefundListOut', refundListBody([refundFixture()])],
  ])('%s', (schema, body) => {
    expect(schemaErrors(schema, body)).toEqual([]);
  });
});
