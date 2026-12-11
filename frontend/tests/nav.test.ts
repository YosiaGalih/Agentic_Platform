import { describe, expect, it } from 'vitest';

import { isLive, NAV_MODULES, navigationFor } from '@/lib/nav';
import type { Me } from '@/lib/types';

import { BU, makeMe, unit } from './fixtures';

function childHrefs(me: Me | null): string[] {
  return navigationFor(me).flatMap((module) => (module.children ?? []).map((child) => child.href));
}

describe('NAV_MODULES', () => {
  it('lists the 14 blueprint modules in order', () => {
    expect(NAV_MODULES.map((module) => module.label)).toEqual([
      'Home / Office',
      'AI Agents Office',
      'Creative Studio',
      'Stock Video Business',
      'Client Projects',
      'KOPI BUKA TUTUP',
      'Marketing & Social Media',
      'Orders & Customers',
      'Sales & Finance',
      'Reports & Analytics',
      'Asset Library',
      'Knowledge Base',
      'Approvals',
      'Settings & Integrations',
    ]);
  });

  it('marks only Office and Settings as live and tags the rest with their phase', () => {
    const phases = Object.fromEntries(NAV_MODULES.map((module) => [module.key, module.phase]));
    expect(phases).toEqual({
      office: 0,
      agents: 1,
      creative: 2,
      stock: 3,
      client: 4,
      kopi: 5,
      marketing: 5,
      orders: 5,
      finance: 5,
      reports: 5,
      assets: 2,
      knowledge: 1,
      approvals: 1,
      settings: 0,
    });
    expect(NAV_MODULES.filter(isLive).map((module) => module.key)).toEqual(['office', 'settings']);
    for (const entry of NAV_MODULES.filter((candidate) => !isLive(candidate))) {
      expect(entry.href).toBeUndefined();
      expect(entry.children).toBeUndefined();
    }
  });
});

describe('navigationFor', () => {
  it('keeps all 14 modules for every user, including disabled ones', () => {
    expect(navigationFor(null)).toHaveLength(14);
    expect(navigationFor(makeMe({ global_permissions: [], business_units: [] }))).toHaveLength(14);
  });

  it('shows every Phase 0 destination to the Owner', () => {
    expect(childHrefs(makeMe())).toEqual(['/tasks', '/settings/sessions', '/settings/users', '/audit']);
  });

  it('hides Users and Audit from a business-unit operator', () => {
    const operator = makeMe({
      global_permissions: [],
      business_units: [unit(BU.stock)],
    });
    expect(childHrefs(operator)).toEqual(['/tasks', '/settings/sessions']);
  });

  it('shows Audit but not Users to a global auditor', () => {
    const auditor = makeMe({
      global_permissions: ['audit.read'],
      business_units: [unit(BU.stock, ['office.overview.read', 'tasks.read'])],
    });
    expect(childHrefs(auditor)).toEqual(['/tasks', '/settings/sessions', '/audit']);
  });

  it('does not treat a business-unit scoped audit.read as global (DESIGN §7)', () => {
    const scopedAuditor = makeMe({
      global_permissions: [],
      business_units: [unit(BU.kopi, ['audit.read', 'users.read'])],
    });
    expect(childHrefs(scopedAuditor)).toEqual(['/settings/sessions']);
  });

  it('shows only Sessions to a user without permissions or without a session', () => {
    expect(childHrefs(makeMe({ global_permissions: [], business_units: [] }))).toEqual(['/settings/sessions']);
    expect(childHrefs(null)).toEqual(['/settings/sessions']);
  });

  it('does not mutate the module definitions', () => {
    const before = JSON.stringify(NAV_MODULES);
    navigationFor(makeMe({ global_permissions: [], business_units: [] }));
    expect(JSON.stringify(NAV_MODULES)).toBe(before);
  });
});
