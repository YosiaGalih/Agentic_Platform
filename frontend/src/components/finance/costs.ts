import { COMPANY } from '@/lib/financeFormat';
import { busWith, canForUnit } from '@/lib/permissions';
import { visibleText } from '@/lib/safeText';
import type { Me } from '@/lib/types';

/** The whole company in an address or a select, where a unit has its id. */
export const COMPANY_KEY = 'company';

export interface CostPlace {
  value: string;
  label: string;
}

/** The units a person holds the permission in, and "Bersama" for who holds it for the whole company. */
export function costPlaces(me: Me | null, permission: string): CostPlace[] {
  const units = busWith(me, permission).map((unit) => ({ value: unit.id, label: visibleText(unit.name) }));
  return canForUnit(me, permission, null) ? [...units, { value: COMPANY_KEY, label: `${COMPANY} (semua unit)` }] : units;
}

/** The name of the unit a cost belongs to, or "Bersama". */
export function placeName(me: Me | null, businessUnitId: string | null): string {
  if (businessUnitId === null) {
    return COMPANY;
  }
  const unit = me?.business_units.find((item) => item.id === businessUnitId);
  return unit === undefined ? 'Unit lain' : visibleText(unit.name);
}

export const expensePath = (id: string) => `/finance/expenses/${id}`;
export const expenseApi = (id: string) => `/api/v1/finance/expenses/${id}`;
