'use client';

import { jakartaToday } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { KopiDrawer } from '@/lib/types';

/**
 * The unit's current business date. The unit's cut-off hour decides it, so the browser cannot compute it: it is
 * read from the drawer of the day (GET /kopi/cash-movements), which Finance and the Owner may read. A reader
 * without kopi.cash.record, or when the drawer cannot be read, falls back to today's date in Jakarta; the API
 * refuses a date after the business date anyway.
 */
export function useCurrentBusinessDate(unitId: string | null): string | null {
  const me = useMe();
  const readsDrawer = Boolean(unitId && canKopi(me, PERMISSIONS.kopiCashRecord, unitId));
  const drawer = useApiResource<KopiDrawer>(readsDrawer ? '/api/v1/kopi/cash-movements' : null, { business_unit_id: unitId ?? undefined });
  if (!unitId) return null;
  if (!readsDrawer) return jakartaToday();
  return drawer.data?.business_date ?? (drawer.error ? jakartaToday() : null);
}

/** `"2026-12-20"` moved by whole days on the calendar (no time zone involved). */
export function shiftDate(day: string, days: number): string {
  const [year, month, date] = day.split('-').map(Number);
  const moved = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, (date ?? 1) + days));
  return moved.toISOString().slice(0, 10);
}
