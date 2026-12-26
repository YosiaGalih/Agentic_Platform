'use client';

import { jakartaToday } from '@/lib/clientFormat';
import { useApiResource } from '@/lib/hooks';
import { canKopi, PERMISSIONS } from '@/lib/permissions';
import { useMe } from '@/lib/session';
import type { KopiSettings } from '@/lib/types';

export interface BusinessDay {
  /** The unit's current business date, or null while it loads. */
  date: string | null;
  /** The hour (WIB) the next business day starts, or null when it could not be read. */
  cutoffHour: number | null;
}

const NONE: BusinessDay = { date: null, cutoffHour: null };

/**
 * The unit's current business day. The unit's cut-off hour decides it, so the browser cannot compute it: it is read
 * from GET /kopi/settings, which every Kopi role may read (kopi.catalog.read), so the night before the cut-off is
 * still the earlier date. A reader without that permission, or when the settings cannot be read, falls back to
 * today's date in Jakarta with no cut-off hour; the API refuses a date after the business date anyway.
 */
export function useBusinessDay(unitId: string | null): BusinessDay {
  const me = useMe();
  const reads = Boolean(unitId && canKopi(me, PERMISSIONS.kopiCatalogRead, unitId));
  const settings = useApiResource<KopiSettings>(reads ? '/api/v1/kopi/settings' : null, { business_unit_id: unitId ?? undefined });
  if (!unitId) return NONE;
  if (!reads || settings.error) return { date: jakartaToday(), cutoffHour: null };
  return { date: settings.data?.business_date ?? null, cutoffHour: settings.data?.day_cutoff_hour ?? null };
}

/** The unit's current business date (see useBusinessDay). */
export function useCurrentBusinessDate(unitId: string | null): string | null {
  return useBusinessDay(unitId).date;
}

/** Whether `value` is a day of the calendar as the API writes it (`2026-12-20`). */
export function isCalendarDate(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) && shiftDate(value, 0) === value;
}

/** `"2026-12-20"` moved by whole days on the calendar (no time zone involved). */
export function shiftDate(day: string, days: number): string {
  const [year, month, date] = day.split('-').map(Number);
  const moved = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, (date ?? 1) + days));
  return moved.toISOString().slice(0, 10);
}
