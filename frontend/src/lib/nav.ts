import { hasAnyBu, hasGlobal, PERMISSIONS } from './permissions';
import type { Me } from './types';

/**
 * Sidebar model: the 14 modules of the blueprint (END_TO_END_DESIGN §3.1) in
 * order. Phase 0 only builds a few live destinations; the rest are listed as
 * disabled with the phase in which they are planned.
 */

export interface NavRequirement {
  /** Permission that must be granted through a GLOBAL grant. */
  global?: string;
  /** Permission that must be granted in at least one business unit. */
  anyBusinessUnit?: string;
}

export interface NavLink {
  key: string;
  label: string;
  href: string;
  requires?: NavRequirement;
}

export interface NavModule {
  key: string;
  label: string;
  /** Present only for modules that are live in Phase 0. */
  href?: string;
  /** Phase in which the module becomes available (0 = live now). */
  phase: number;
  children?: NavLink[];
}

export const NAV_MODULES: readonly NavModule[] = [
  {
    key: 'office',
    label: 'Home / Office',
    href: '/',
    phase: 0,
    children: [{ key: 'tasks', label: 'Tasks', href: '/tasks', requires: { anyBusinessUnit: PERMISSIONS.tasksRead } }],
  },
  { key: 'agents', label: 'AI Agents Office', phase: 1 },
  { key: 'creative', label: 'Creative Studio', phase: 2 },
  { key: 'stock', label: 'Stock Video Business', phase: 3 },
  { key: 'client', label: 'Client Projects', phase: 4 },
  { key: 'kopi', label: 'KOPI BUKA TUTUP', phase: 5 },
  { key: 'marketing', label: 'Marketing & Social Media', phase: 5 },
  { key: 'orders', label: 'Orders & Customers', phase: 5 },
  { key: 'finance', label: 'Sales & Finance', phase: 5 },
  { key: 'reports', label: 'Reports & Analytics', phase: 5 },
  { key: 'assets', label: 'Asset Library', phase: 2 },
  { key: 'knowledge', label: 'Knowledge Base', phase: 1 },
  { key: 'approvals', label: 'Approvals', phase: 1 },
  {
    key: 'settings',
    label: 'Settings & Integrations',
    phase: 0,
    children: [
      { key: 'sessions', label: 'Sesi Login', href: '/settings/sessions' },
      {
        key: 'users',
        label: 'Pengguna & Role',
        href: '/settings/users',
        requires: { global: PERMISSIONS.usersRead },
      },
      { key: 'audit', label: 'Audit Log', href: '/audit', requires: { global: PERMISSIONS.auditRead } },
    ],
  },
];

export function meetsRequirement(me: Me | null | undefined, requirement: NavRequirement | undefined): boolean {
  if (!requirement) {
    return true;
  }
  if (requirement.global && !hasGlobal(me, requirement.global)) {
    return false;
  }
  if (requirement.anyBusinessUnit && !hasAnyBu(me, requirement.anyBusinessUnit)) {
    return false;
  }
  return true;
}

/**
 * Returns the sidebar for a user: every module stays listed (disabled ones are
 * informational), but live child links the user may not use are removed.
 */
export function navigationFor(me: Me | null | undefined, modules: readonly NavModule[] = NAV_MODULES): NavModule[] {
  return modules.map((module) => {
    if (!module.children) {
      return { ...module };
    }
    return { ...module, children: module.children.filter((child) => meetsRequirement(me, child.requires)) };
  });
}

export function isLive(module: NavModule): boolean {
  return module.phase === 0;
}
