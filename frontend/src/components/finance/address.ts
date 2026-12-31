'use client';

import { useSearchParams } from 'next/navigation';
import { useCallback, useState } from 'react';

import { jakartaToday } from '@/lib/clientFormat';
import { isMonth } from '@/lib/financeFormat';

import { rememberInAddress } from '../clients/useAddressItem';

/** A choice that stays in the address, so the way back from a cost and a new sign-in return to the same page. */
export function useAddressValue<T extends string>(param: string, read: (value: string | null) => T): [T, (value: T) => void] {
  const params = useSearchParams();
  const [value, setValue] = useState<T>(() => read(params.get(param)));
  const change = useCallback(
    (next: T) => {
      setValue(next);
      rememberInAddress(param, next === '' ? null : next);
    },
    [param],
  );
  return [value, change];
}

/** The month of the address, or the running one in WIB. */
export const useAddressMonth = () => useAddressValue('month', (value) => (isMonth(value) ? value : jakartaToday().slice(0, 7)));
