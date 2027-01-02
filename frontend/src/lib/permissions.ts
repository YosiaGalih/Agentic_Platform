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
  // Phase 3: Stock Video Business.
  stockRead: 'stock.read',
  stockEdit: 'stock.edit',
  stockApprove: 'stock.approve',
  stockVideosGenerate: 'stock.videos.generate',
  stockVideosRaiseLimit: 'stock.videos.raise_limit',
  stockPlatformsManage: 'stock.platforms.manage',
  stockRoyaltiesRead: 'stock.royalties.read',
  stockRoyaltiesImport: 'stock.royalties.import',
  stockRoyaltiesApprove: 'stock.royalties.approve',
  socialPublicationsApprove: 'social.publications.approve',
  // Phase 8: Marketing & Social Media.
  marketingRead: 'marketing.read',
  marketingEdit: 'marketing.edit',
  marketingCostsRead: 'marketing.costs.read',
  marketingCostsRecord: 'marketing.costs.record',
  // Phase 4: Client Video Services.
  clientsSummaryRead: 'clients.summary.read',
  clientsRead: 'clients.read',
  clientsEdit: 'clients.edit',
  clientsQuotesEdit: 'clients.quotes.edit',
  clientsQuotesApprove: 'clients.quotes.approve',
  clientsRateCardManage: 'clients.rate_card.manage',
  clientsPreviewsDownload: 'clients.previews.download',
  clientsInvoicesRead: 'clients.invoices.read',
  clientsInvoicesIssue: 'clients.invoices.issue',
  clientsInvoicesVoid: 'clients.invoices.void',
  clientsPaymentsRecord: 'clients.payments.record',
  clientsPaymentsVerify: 'clients.payments.verify',
  clientsRefundsRequest: 'clients.refunds.request',
  clientsRefundsApprove: 'clients.refunds.approve',
  clientsProjectsCancel: 'clients.projects.cancel',
  clientsReportsRead: 'clients.reports.read',
  clientsOverridesGrant: 'clients.overrides.grant',
  // Phase 5: KOPI BUKA TUTUP.
  kopiCatalogRead: 'kopi.catalog.read',
  kopiCatalogManage: 'kopi.catalog.manage',
  kopiCostsRead: 'kopi.costs.read',
  kopiInventoryRecord: 'kopi.inventory.record',
  kopiInventoryApprove: 'kopi.inventory.approve',
  kopiOrdersRead: 'kopi.orders.read',
  kopiOrdersManage: 'kopi.orders.manage',
  kopiCustomersRead: 'kopi.customers.read',
  kopiDiscountsApprove: 'kopi.discounts.approve',
  kopiRefundsRequest: 'kopi.refunds.request',
  kopiRefundsApprove: 'kopi.refunds.approve',
  kopiCashRecord: 'kopi.cash.record',
  kopiDaycloseManage: 'kopi.dayclose.manage',
  kopiPayoutsRecord: 'kopi.payouts.record',
  kopiReportsRead: 'kopi.reports.read',
  // Phase 6: controlled autonomy.
  agentEvalsRead: 'agent_evals.read',
  agentEvalsRun: 'agent_evals.run',
  automationsRead: 'automations.read',
  automationsActivate: 'automations.activate',
  automationsStop: 'automations.stop',
  insightsRead: 'insights.read',
  insightsManage: 'insights.manage',
  // Phase 9: finance over the units.
  financeRead: 'finance.read',
  financeExpensesRecord: 'finance.expenses.record',
  financeExpensesApprove: 'finance.expenses.approve',
  financePeriodsClose: 'finance.periods.close',
  knowledgeRead: 'knowledge.read',
  knowledgeEdit: 'knowledge.edit',
  knowledgeApprove: 'knowledge.approve',
  // Phase 10: personal data and the health of the system.
  privacyManage: 'privacy.manage',
  systemHealthRead: 'system.health.read',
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

/** The roles that act for the whole company when they hold everywhere (policy.py). */
const COMPANY_ROLES: Readonly<Record<string, readonly string[]>> = {
  [PERMISSIONS.financeRead]: ['owner', 'finance', 'viewer_auditor'],
  [PERMISSIONS.financeExpensesRecord]: ['owner', 'finance'],
  [PERMISSIONS.financeExpensesApprove]: ['owner'],
  [PERMISSIONS.knowledgeEdit]: ['owner', 'administrator'],
  [PERMISSIONS.knowledgeApprove]: ['owner'],
};

/** A permission for records of one unit, or for those of the whole company (`null`: "Bersama" in finance, "Semua unit" in the Knowledge Base). */
export function canForUnit(me: Me | null | undefined, permission: string, businessUnitId: string | null): boolean {
  if (businessUnitId !== null) {
    return hasInBu(me, permission, businessUnitId);
  }
  const roles = COMPANY_ROLES[permission] ?? [];
  return (me?.roles ?? []).some((grant) => grant.scope_type === 'GLOBAL' && roles.includes(grant.role));
}

/** The unit code whose data the stock module holds (docs/phase-3/DESIGN.md section 5). */
export const STOCK_UNIT_CODE = 'STOCK_VIDEO';

/** STOCK_VIDEO units in which the user holds `permission`. */
export function stockUnitsWith(me: Me | null | undefined, permission: string): MeBusinessUnit[] {
  return busWith(me, permission).filter((bu) => bu.code === STOCK_UNIT_CODE);
}

/** True when `businessUnitId` is a STOCK_VIDEO unit of the user's scope. */
export function isStockUnit(me: Me | null | undefined, businessUnitId: string | null | undefined): boolean {
  return Boolean(me?.business_units.some((bu) => bu.id === businessUnitId && bu.code === STOCK_UNIT_CODE));
}

/** The permission held in that STOCK_VIDEO unit, or in any of them when no unit is given. */
function stockCan(me: Me | null | undefined, permission: string, businessUnitId?: string): boolean {
  if (businessUnitId === undefined) {
    return stockUnitsWith(me, permission).length > 0;
  }
  return isStockUnit(me, businessUnitId) && hasInBu(me, permission, businessUnitId);
}

/** The Owner (a global role): the one approver who may approve their own stock submission (DESIGN 5.6). */
export function isGlobalOwner(me: Me | null | undefined): boolean {
  return (me?.roles ?? []).some((grant) => grant.role === 'owner' && grant.scope_type === 'GLOBAL');
}

export function canReadStock(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockRead, businessUnitId);
}

export function canEditStock(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockEdit, businessUnitId);
}

export function canApproveStock(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockApprove, businessUnitId);
}

/** Starting, revising, stopping and continuing automatic video: what costs AI money (docs/phase-7/DESIGN.md §9). */
export function canGenerateVideos(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockVideosGenerate, businessUnitId);
}

/** Letting one video cost more than the limit per video is the Owner's word (docs/phase-11/DESIGN.md §3). */
export function canRaiseVideoLimit(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockVideosRaiseLimit, businessUnitId);
}

export function canManagePlatforms(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockPlatformsManage, businessUnitId);
}

export function canReadRoyalties(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockRoyaltiesRead, businessUnitId);
}

export function canImportRoyalties(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockRoyaltiesImport, businessUnitId);
}

export function canApproveRoyalties(me: Me | null | undefined, businessUnitId?: string): boolean {
  return stockCan(me, PERMISSIONS.stockRoyaltiesApprove, businessUnitId);
}

/** The unit code whose data the client module holds (docs/phase-4/DESIGN.md section 4). */
export const CLIENT_UNIT_CODE = 'CLIENT_SERVICES';

/** CLIENT_SERVICES units in which the user holds `permission`. */
export function clientUnitsWith(me: Me | null | undefined, permission: string): MeBusinessUnit[] {
  return busWith(me, permission).filter((bu) => bu.code === CLIENT_UNIT_CODE);
}

/** The permission held in that CLIENT_SERVICES unit, or in any of them when no unit is given. */
function clientCan(me: Me | null | undefined, permission: string, businessUnitId?: string): boolean {
  if (businessUnitId === undefined) {
    return clientUnitsWith(me, permission).length > 0;
  }
  return clientUnitsWith(me, permission).some((bu) => bu.id === businessUnitId);
}

/** Names-only reader (the Administrator): client names and statuses, no contacts and no money. */
export function canReadClientSummary(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsSummaryRead, businessUnitId);
}

export function canReadClients(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsRead, businessUnitId);
}

export function canEditClients(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsEdit, businessUnitId);
}

export function canEditQuotes(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsQuotesEdit, businessUnitId);
}

export function canApproveQuotes(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsQuotesApprove, businessUnitId);
}

export function canManageClientSettings(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsRateCardManage, businessUnitId);
}

/** Sales/CS, Creative Operators and the Owner save a client video's watermarked preview. */
export function canDownloadPreviews(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsPreviewsDownload, businessUnitId);
}

/** The Owner's exceptions to the production, revision and final-file gates (step-up and a reason). */
export function canGrantOverrides(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsOverridesGrant, businessUnitId);
}

/** Invoices, payments, receipts and refunds of the unit (Sales/CS, Finance, Owner). */
export function canReadInvoices(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsInvoicesRead, businessUnitId);
}

export function canIssueInvoices(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsInvoicesIssue, businessUnitId);
}

export function canVoidInvoices(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsInvoicesVoid, businessUnitId);
}

export function canRecordPayments(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsPaymentsRecord, businessUnitId);
}

/** Verifying, rejecting and reversing payments and adding withholding slips (Finance, Owner). */
export function canVerifyPayments(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsPaymentsVerify, businessUnitId);
}

export function canRequestRefunds(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsRefundsRequest, businessUnitId);
}

export function canApproveRefunds(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsRefundsApprove, businessUnitId);
}

export function canCancelProjects(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsProjectsCancel, businessUnitId);
}

export function canReadClientReports(me: Me | null | undefined, businessUnitId?: string): boolean {
  return clientCan(me, PERMISSIONS.clientsReportsRead, businessUnitId);
}

/** Starting a video's studio work and asking again for a failed preview need creative.edit in the unit. */
export function canEditCreativeIn(me: Me | null | undefined, businessUnitId: string): boolean {
  return hasInBu(me, PERMISSIONS.creativeEdit, businessUnitId);
}

/** The unit code whose data the Kopi module holds (docs/phase-5/DESIGN.md section 4). */
export const KOPI_UNIT_CODE = 'KOPI_RETAIL';

/** KOPI_RETAIL units in which the user holds `permission`. */
export function kopiUnitsWith(me: Me | null | undefined, permission: string): MeBusinessUnit[] {
  return busWith(me, permission).filter((bu) => bu.code === KOPI_UNIT_CODE);
}

/**
 * The permission held in that KOPI_RETAIL unit, or in any of them when no unit is given. Presentation only:
 * e.g. the HPP column is not rendered without kopi.costs.read, and the API sends no cost to such a user anyway.
 */
export function canKopi(me: Me | null | undefined, permission: string, businessUnitId?: string): boolean {
  const units = kopiUnitsWith(me, permission);
  return businessUnitId === undefined ? units.length > 0 : units.some((bu) => bu.id === businessUnitId);
}

/**
 * The units that publish, each with its own permissions (docs/phase-8/DESIGN.md section 5): one of them counts only in
 * the unit it is for, so `marketing.edit` in the Stock unit opens nothing. Client Services publishes nothing.
 */
const PUBLISHING: Readonly<Record<string, { read: string; edit: string }>> = {
  [STOCK_UNIT_CODE]: { read: PERMISSIONS.stockRead, edit: PERMISSIONS.stockEdit },
  [KOPI_UNIT_CODE]: { read: PERMISSIONS.marketingRead, edit: PERMISSIONS.marketingEdit },
};

const publishingRules = (code: string) => (Object.hasOwn(PUBLISHING, code) ? PUBLISHING[code] : undefined);

/** Units whose calendar and publications the user may read, or write. */
export function publishingUnitsWith(me: Me | null | undefined, action: 'read' | 'edit'): MeBusinessUnit[] {
  return (me?.business_units ?? []).filter((bu) => {
    const rules = publishingRules(bu.code);
    return rules !== undefined && bu.permissions.includes(rules[action]);
  });
}

export function canReadPublications(me: Me | null | undefined, businessUnitId: string): boolean {
  return publishingUnitsWith(me, 'read').some((bu) => bu.id === businessUnitId);
}

/** Planning posts, asking to publish them, uploading what was approved and recording its address. */
export function canEditPosts(me: Me | null | undefined, businessUnitId: string): boolean {
  return publishingUnitsWith(me, 'edit').some((bu) => bu.id === businessUnitId);
}

/** Deciding on a publication (docs/phase-7/DESIGN.md §9); the API asks for a second factor as well. */
export function canApprovePublications(me: Me | null | undefined, businessUnitId: string): boolean {
  return busWith(me, PERMISSIONS.socialPublicationsApprove).some((bu) => bu.id === businessUnitId && publishingRules(bu.code) !== undefined);
}

/** Watching the very file that goes out. Who may not sees the library's own preview of it. */
export function canWatchPublication(me: Me | null | undefined, businessUnitId: string): boolean {
  return (
    canEditPosts(me, businessUnitId) ||
    canApprovePublications(me, businessUnitId) ||
    hasInBu(me, PERMISSIONS.assetsDownloadOriginal, businessUnitId)
  );
}
