import { clientUnitsWith, hasAnyBu, hasGlobal, kopiUnitsWith, PERMISSIONS, publishingUnitsWith, stockUnitsWith } from './permissions';
import type { Me } from './types';

/**
 * Sidebar model: the 14 modules of the blueprint (END_TO_END_DESIGN §3.1) in
 * order. Modules of the current phase or earlier are live; the rest are listed
 * as disabled with the phase in which they are planned.
 * A live module that has no page yet is listed as being built. Showing or
 * hiding a link is presentation only: the API authorizes every request again.
 */

/** The phase this build delivers (docs/phase-9/DESIGN.md). */
export const CURRENT_PHASE = 10;

export interface NavRequirement {
  /** Permission that must be granted through a GLOBAL grant. */
  global?: string;
  /** Permission that must be granted in at least one business unit. */
  anyBusinessUnit?: string;
  /** At least one of these permissions, granted in a STOCK_VIDEO unit (the only units with stock data). */
  stockUnitAnyOf?: readonly string[];
  /** At least one of these permissions, granted in a CLIENT_SERVICES unit (the only units with client data). */
  clientUnitAnyOf?: readonly string[];
  /** At least one of these permissions, granted in a KOPI_RETAIL unit (the only units with Kopi data). */
  kopiUnitAnyOf?: readonly string[];
  /** May read the calendar and the publications of at least one unit that publishes. */
  publishingUnit?: true;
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
  /** Present only for live modules that have a page of their own. */
  href?: string;
  /** Phase in which the module becomes available (live when <= CURRENT_PHASE). */
  phase: number;
  /** Permission needed to open the module's own page. */
  requires?: NavRequirement;
  /** Set by `navigationFor`: the module is live but the user lacks `requires` (no link is rendered). */
  locked?: boolean;
  children?: NavLink[];
}

export const NAV_MODULES: readonly NavModule[] = [
  {
    key: 'office',
    label: 'Home / Office',
    href: '/',
    phase: 0,
    children: [
      { key: 'tasks', label: 'Tasks', href: '/tasks', requires: { anyBusinessUnit: PERMISSIONS.tasksRead } },
      // docs/phase-6/DESIGN.md section 12: the Owner's page over the three units, above their own reports.
      { key: 'insights', label: 'Ringkasan & Rekomendasi', href: '/insights', requires: { global: PERMISSIONS.insightsRead } },
    ],
  },
  {
    key: 'agents',
    label: 'AI Agents Office',
    href: '/agents',
    phase: 1,
    requires: { anyBusinessUnit: PERMISSIONS.agentsRead },
    children: [
      { key: 'agent-automations', label: 'Otomatisasi', href: '/agents/automations', requires: { global: PERMISSIONS.automationsRead } },
      { key: 'agent-evals', label: 'Evaluasi AI', href: '/agents/evals', requires: { global: PERMISSIONS.agentEvalsRead } },
    ],
  },
  {
    key: 'creative',
    label: 'Creative Studio',
    href: '/studio',
    phase: 2,
    requires: { anyBusinessUnit: PERMISSIONS.creativeRead },
  },
  {
    key: 'stock',
    label: 'Stock Video Business',
    href: '/stock',
    phase: 3,
    // DESIGN section 12: the menu is for holders of stock.read or stock.royalties.read.
    requires: { stockUnitAnyOf: [PERMISSIONS.stockRead, PERMISSIONS.stockRoyaltiesRead] },
    children: [
      {
        key: 'stock-videos',
        label: 'Video Otomatis',
        href: '/stock/videos',
        requires: { stockUnitAnyOf: [PERMISSIONS.stockRead] },
      },
      { key: 'stock-ideas', label: 'Ide', href: '/stock/ideas', requires: { stockUnitAnyOf: [PERMISSIONS.stockRead] } },
      {
        key: 'stock-items',
        label: 'Katalog item',
        href: '/stock/items',
        requires: { stockUnitAnyOf: [PERMISSIONS.stockRead] },
      },
      {
        key: 'stock-royalties',
        label: 'Royalti',
        href: '/stock/royalties',
        requires: { stockUnitAnyOf: [PERMISSIONS.stockRoyaltiesRead] },
      },
      {
        key: 'stock-reports',
        label: 'Laporan',
        href: '/stock/reports',
        requires: { stockUnitAnyOf: [PERMISSIONS.stockRoyaltiesRead] },
      },
    ],
  },
  {
    // The blueprint's "Client Projects" module; docs/phase-4/DESIGN.md section 12 names the menu "Klien" and opens it
    // to holders of clients.summary.read (names only), while quotes need clients.read.
    key: 'client',
    label: 'Klien',
    href: '/clients',
    phase: 4,
    requires: { clientUnitAnyOf: [PERMISSIONS.clientsSummaryRead] },
    children: [
      {
        // The project board shows names, stages and dates to every summary reader; money only to invoice readers.
        key: 'client-projects',
        label: 'Proyek',
        href: '/clients/projects',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsSummaryRead] },
      },
      {
        key: 'client-quotes',
        label: 'Penawaran',
        href: '/clients/quotes',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsRead] },
      },
      // Money (DESIGN section 12): invoices, payments and refunds for every invoice reader; reports for Finance.
      {
        key: 'client-invoices',
        label: 'Invoice',
        href: '/clients/invoices',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsInvoicesRead] },
      },
      {
        key: 'client-payments',
        label: 'Pembayaran',
        href: '/clients/payments',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsInvoicesRead] },
      },
      {
        key: 'client-refunds',
        label: 'Refund',
        href: '/clients/refunds',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsInvoicesRead] },
      },
      {
        key: 'client-reports',
        label: 'Laporan',
        href: '/clients/reports',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsReportsRead] },
      },
    ],
  },
  {
    // docs/phase-5/DESIGN.md section 12: the Kopi menu, each page for the permission its API asks for.
    key: 'kopi',
    label: 'KOPI BUKA TUTUP',
    href: '/kopi',
    phase: 5,
    requires: { kopiUnitAnyOf: [PERMISSIONS.kopiCatalogRead] },
    children: [
      {
        key: 'kopi-kasir',
        label: 'Kasir',
        href: '/kopi/kasir',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiOrdersManage] },
      },
      {
        key: 'kopi-orders',
        label: 'Pesanan',
        href: '/kopi/orders',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiOrdersRead] },
      },
      {
        key: 'kopi-customers',
        label: 'Pelanggan',
        href: '/kopi/customers',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiOrdersRead] },
      },
      {
        key: 'kopi-refunds',
        label: 'Refund Kopi',
        href: '/kopi/refunds',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiOrdersRead] },
      },
      {
        key: 'kopi-products',
        label: 'Produk & Harga',
        href: '/kopi/products',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiCatalogRead] },
      },
      {
        key: 'kopi-items',
        label: 'Bahan & Stok',
        href: '/kopi/items',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiCatalogRead] },
      },
      {
        key: 'kopi-receipts',
        label: 'Pembelian',
        href: '/kopi/receipts',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiInventoryRecord] },
      },
      {
        key: 'kopi-production',
        label: 'Produksi',
        href: '/kopi/production',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiInventoryRecord] },
      },
      {
        key: 'kopi-stock-counts',
        label: 'Stock Opname',
        href: '/kopi/stock-counts',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiInventoryRecord, PERMISSIONS.kopiInventoryApprove] },
      },
      {
        key: 'kopi-waste',
        label: 'Waste',
        href: '/kopi/waste',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiInventoryRecord] },
      },
      {
        key: 'kopi-cash',
        label: 'Kas Laci',
        href: '/kopi/cash',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiCashRecord] },
      },
      {
        key: 'kopi-day-close',
        label: 'Tutup Hari',
        href: '/kopi/day-close',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiDaycloseManage] },
      },
      {
        key: 'kopi-payouts',
        label: 'Pencairan Marketplace',
        href: '/kopi/payouts',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiPayoutsRecord] },
      },
      {
        key: 'kopi-reports',
        label: 'Laporan Kopi',
        href: '/kopi/reports',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiReportsRead] },
      },
      {
        key: 'kopi-settings',
        label: 'Pengaturan Kopi',
        href: '/kopi/settings',
        requires: { kopiUnitAnyOf: [PERMISSIONS.kopiCatalogManage] },
      },
    ],
  },
  {
    // docs/phase-8/DESIGN.md section 9: the calendar and the publications of every unit that publishes.
    key: 'marketing',
    label: 'Marketing & Social Media',
    href: '/marketing',
    phase: 8,
    requires: { publishingUnit: true },
    children: [
      // Finance records what campaigns cost and has no calendar.
      { key: 'campaigns', label: 'Kampanye', href: '/marketing/campaigns', requires: { kopiUnitAnyOf: [PERMISSIONS.marketingRead, PERMISSIONS.marketingCostsRead] } },
      { key: 'publications', label: 'Publikasi', href: '/publications', requires: { publishingUnit: true } },
      { key: 'brand-voice', label: 'Gaya bahasa', href: '/marketing/brand-voice', requires: { kopiUnitAnyOf: [PERMISSIONS.marketingRead] } },
    ],
  },
  // docs/phase-5/IMPLEMENTATION_PLAN.md decision 15: orders and reports are shortcuts to the Kopi pages.
  {
    key: 'orders',
    label: 'Orders & Customers',
    href: '/kopi/orders',
    phase: 5,
    requires: { kopiUnitAnyOf: [PERMISSIONS.kopiOrdersRead] },
  },
  {
    key: 'finance',
    label: 'Sales & Finance',
    href: '/finance',
    phase: 9,
    // docs/phase-9/DESIGN.md section 8. Closing the day of the shop stays in its own menu.
    requires: { anyBusinessUnit: PERMISSIONS.financeRead },
    children: [
      { key: 'finance-expenses', label: 'Biaya & Tagihan', href: '/finance/expenses', requires: { anyBusinessUnit: PERMISSIONS.financeRead } },
      { key: 'finance-receivables', label: 'Piutang', href: '/finance/receivables', requires: { anyBusinessUnit: PERMISSIONS.financeRead } },
      { key: 'finance-cash-flow', label: 'Arus Kas', href: '/finance/cash-flow', requires: { anyBusinessUnit: PERMISSIONS.financeRead } },
    ],
  },
  {
    key: 'reports',
    label: 'Reports & Analytics',
    href: '/kopi/reports',
    phase: 5,
    requires: { kopiUnitAnyOf: [PERMISSIONS.kopiReportsRead] },
  },
  {
    key: 'assets',
    label: 'Asset Library',
    href: '/assets',
    phase: 2,
    requires: { anyBusinessUnit: PERMISSIONS.assetsRead },
  },
  {
    key: 'knowledge',
    label: 'Knowledge Base',
    href: '/knowledge',
    phase: 9,
    requires: { anyBusinessUnit: PERMISSIONS.knowledgeRead },
  },
  {
    key: 'approvals',
    label: 'Approvals',
    href: '/approvals',
    phase: 1,
    requires: { anyBusinessUnit: PERMISSIONS.approvalsRead },
  },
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
      {
        key: 'integrations',
        label: 'Integrasi',
        href: '/settings/integrations',
        requires: { global: PERMISSIONS.agentUsageRead },
      },
      { key: 'audit', label: 'Audit Log', href: '/audit', requires: { global: PERMISSIONS.auditRead } },
      { key: 'privacy', label: 'Data Pribadi', href: '/privacy', requires: { global: PERMISSIONS.privacyManage } },
      { key: 'system', label: 'Kesehatan Sistem', href: '/system', requires: { global: PERMISSIONS.systemHealthRead } },
      {
        key: 'stock-platforms',
        label: 'Marketplace Stock',
        href: '/settings/stock-platforms',
        requires: { stockUnitAnyOf: [PERMISSIONS.stockPlatformsManage] },
      },
      {
        key: 'client-settings',
        label: 'Rate card & profil klien',
        href: '/clients/settings',
        requires: { clientUnitAnyOf: [PERMISSIONS.clientsRateCardManage] },
      },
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
  if (
    requirement.stockUnitAnyOf &&
    !requirement.stockUnitAnyOf.some((permission) => stockUnitsWith(me, permission).length > 0)
  ) {
    return false;
  }
  if (
    requirement.clientUnitAnyOf &&
    !requirement.clientUnitAnyOf.some((permission) => clientUnitsWith(me, permission).length > 0)
  ) {
    return false;
  }
  if (
    requirement.kopiUnitAnyOf &&
    !requirement.kopiUnitAnyOf.some((permission) => kopiUnitsWith(me, permission).length > 0)
  ) {
    return false;
  }
  return !requirement.publishingUnit || publishingUnitsWith(me, 'read').length > 0;
}

export function isLive(module: NavModule): boolean {
  return module.phase <= CURRENT_PHASE;
}

/**
 * Returns the sidebar for a user: every module stays listed (disabled ones are
 * informational), live modules the user may not open lose their link, and live
 * child links the user may not use are removed.
 */
export function navigationFor(me: Me | null | undefined, modules: readonly NavModule[] = NAV_MODULES): NavModule[] {
  return modules.map((module) => {
    const entry: NavModule = { ...module };
    if (isLive(module) && module.requires && !meetsRequirement(me, module.requires)) {
      delete entry.href;
      entry.locked = true;
    }
    if (module.children) {
      entry.children = module.children.filter((child) => meetsRequirement(me, child.requires));
    }
    return entry;
  });
}

/** Every address of the menu this person can open, for links elsewhere that must not end at a closed door. */
export function openPaths(me: Me | null | undefined): ReadonlySet<string> {
  return new Set(
    navigationFor(me)
      .filter(isLive)
      .flatMap((module) => [module.href, ...(module.children ?? []).map((child) => child.href)])
      .filter((href) => href !== undefined),
  );
}
