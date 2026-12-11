'use client';

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';

import type { MeBusinessUnit } from './types';

/** "all" means "every business unit the user can see" (Semua Bisnis). */
export type BusinessUnitSelection = 'all' | string;

const STORAGE_KEY = 'kbt.selectedBusinessUnit';

interface BusinessUnitContextValue {
  selected: BusinessUnitSelection;
  select: (value: BusinessUnitSelection) => void;
  visibleUnits: MeBusinessUnit[];
}

const BusinessUnitContext = createContext<BusinessUnitContextValue | null>(null);

function readStored(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function BusinessUnitProvider({
  visibleUnits,
  children,
}: {
  visibleUnits: MeBusinessUnit[];
  children: ReactNode;
}) {
  const [stored, setStored] = useState<string | null>(() => (typeof window === 'undefined' ? null : readStored()));

  // The stored value is only a preference; it is ignored unless the unit is still visible.
  const selected: BusinessUnitSelection =
    stored && visibleUnits.some((unit) => unit.id === stored) ? stored : 'all';

  const select = useCallback((value: BusinessUnitSelection) => {
    setStored(value === 'all' ? null : value);
    try {
      if (value === 'all') {
        window.localStorage.removeItem(STORAGE_KEY);
      } else {
        window.localStorage.setItem(STORAGE_KEY, value);
      }
    } catch {
      // Storage may be unavailable (private mode); the selection still works in memory.
    }
  }, []);

  const value = useMemo(() => ({ selected, select, visibleUnits }), [selected, select, visibleUnits]);

  return <BusinessUnitContext.Provider value={value}>{children}</BusinessUnitContext.Provider>;
}

export function useBusinessUnit(): BusinessUnitContextValue {
  const context = useContext(BusinessUnitContext);
  if (!context) {
    throw new Error('useBusinessUnit must be used inside <BusinessUnitProvider>');
  }
  return context;
}
