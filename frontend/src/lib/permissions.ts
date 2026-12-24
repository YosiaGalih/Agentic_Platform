import type { Me, MeBusinessUnit } from './types';

/**
 * Permission helpers over the `/api/v1/me` payload. They only decide what the
 * UI shows; every request is authorized again by the API (deny by default).
 */

export const PERMISSIONS = {
  usersRead: 'users.read',
  usersManage: 'users.manage',
  rolesAssign: 'roles.assign',
  rolesAssignPrivileged: 'roles.assign_privileged',
  auditRead: 'audit.read',
  officeOverviewRead: 'office.overview.read',
  tasksRead: 'tasks.read',
  tasksCreate: 'tasks.create',
  tasksUpdate: 'tasks.update',
  agentsRead: 'agents.read',
  agentsManage: 'agents.manage',
  agentRunsRead: 'agent_runs.read',
  agentRunsCreate: 'agent_runs.create',
  agentUsageRead: 'agent_usage.read',
  approvalsRead: 'approvals.read',
  approvalsDecide: 'approvals.decide',
  approvalsDecideHigh: 'approvals.decide_high',
  // Phase 2: Asset Library and Creative Studio.
  assetsRead: 'assets.read',
  assetsUpload: 'assets.upload',
  assetsArchive: 'assets.archive',
  assetsDownloadOriginal: 'assets.download_original',
  creativeRead: 'creative.read',
  creativeEdit: 'creative.edit',
  creativeApprove: 'creative.approve',
  deliveriesManage: 'deliveries.manage',
} as const;

export type Permission = (typeof PERMISSIONS)[keyof typeof PERMISSIONS];

export function hasGlobal(me: Me | null | undefined, permission: string): boolean {
  return Boolean(me?.global_permissions.includes(permission));
}

export function hasInBu(me: Me | null | undefined, permission: string, businessUnitId: string): boolean {
  if (!me) {
    return false;
  }
  return me.business_units.some((bu) => bu.id === businessUnitId && bu.permissions.includes(permission));
}

export function busWith(me: Me | null | undefined, permission: string): MeBusinessUnit[] {
  if (!me) {
    return [];
  }
  return me.business_units.filter((bu) => bu.permissions.includes(permission));
}

export function hasAnyBu(me: Me | null | undefined, permission: string): boolean {
  return busWith(me, permission).length > 0;
}

export function businessUnitName(me: Me | null | undefined, businessUnitId: string | null): string {
  if (!businessUnitId) {
    return 'Global';
  }
  return me?.business_units.find((bu) => bu.id === businessUnitId)?.name ?? `Unit ${businessUnitId.slice(0, 8)}`;
}
