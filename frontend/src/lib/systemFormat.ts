import type { Tone } from './format';
import type { SystemCheck, SystemGroup, SystemHealth, SystemLevel } from './types';

export const HEALTH_PATH = '/api/v1/system/health';
export const HEALTH_POLL_MS = 60_000;

export const LEVEL_CHIPS: Record<SystemLevel, { label: string; tone: Tone }> = {
  BAIK: { label: 'Baik', tone: 'success' },
  PERHATIAN: { label: 'Perlu perhatian', tone: 'warning' },
  GAWAT: { label: 'Gawat', tone: 'danger' },
  TIDAK_DIPASANG: { label: 'Tidak dipasang', tone: 'neutral' },
};

export const SYSTEM_GROUPS: ReadonlyArray<{ key: SystemGroup; label: string }> = [
  { key: 'LAYANAN', label: 'Layanan' },
  { key: 'PEKERJAAN', label: 'Pekerjaan' },
  { key: 'DATA', label: 'Data' },
  { key: 'KEAMANAN', label: 'Keamanan' },
];

/** The checks at a level, without those that only follow from another: solving the cause solves them. */
export function troubles({ checks }: SystemHealth, level: SystemLevel): SystemCheck[] {
  return checks.filter((check) => check.level === level && !check.follows);
}

export function healthSentence(health: SystemHealth): string {
  const count = (level: SystemLevel) => troubles(health, level).length;
  const serious = count('GAWAT');
  const attention = count('PERHATIAN');
  if (serious > 0) {
    return `${serious} hal gawat. Kerjakan yang berlabel Gawat lebih dulu.`;
  }
  return attention > 0 ? `${attention} hal perlu perhatian. Tidak ada yang gawat.` : 'Semua baik.';
}
