import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { MappingEditor } from '@/components/stock/MappingEditor';

import { BU } from './fixtures';

describe('MappingEditor', () => {
  it('gives every field an id of its own, so a label leads to its own field', () => {
    const { container } = render(<MappingEditor businessUnitId={BU.stock.id} platformKey="adobe_stock" delimiter="," header={['Currency']} onSaved={vi.fn()} />);
    const ids = Array.from(container.querySelectorAll('[id]'), (element) => element.id);
    expect(ids).toEqual([...new Set(ids)]);
    expect(screen.getByLabelText('Mata uang tetap')).toHaveDisplayValue('Dari kolom mata uang');
  });
});
