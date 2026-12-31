import { describe, expect, it } from 'vitest';

import { CURRENT_PHASE, isLive, NAV_MODULES, navigationFor } from '@/lib/nav';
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
      'Klien',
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

  it('marks the modules that are built as live and the rest as not scheduled', () => {
    expect(CURRENT_PHASE).toBe(9);
    const phases = Object.fromEntries(NAV_MODULES.map((module) => [module.key, module.phase]));
    expect(phases).toEqual({
      office: 0,
      agents: 1,
      creative: 2,
      stock: 3,
      client: 4,
      kopi: 5,
      marketing: 8,
      orders: 5,
      finance: 9,
      reports: 5,
      assets: 2,
      // Not scheduled by the roadmap (END_TO_END_DESIGN §13); a non-goal of Phases 1 and 2.
      knowledge: null,
      approvals: 1,
      settings: 0,
    });
    expect(NAV_MODULES.filter(isLive).map((module) => module.key)).toEqual([
      'office',
      'agents',
      'creative',
      'stock',
      'client',
      'kopi',
      'marketing',
      'orders',
      'finance',
      'reports',
      'assets',
      'approvals',
      'settings',
    ]);
    expect(NAV_MODULES.find((module) => module.key === 'kopi')?.href).toBe('/kopi');
    expect(NAV_MODULES.find((module) => module.key === 'stock')?.href).toBe('/stock');
    expect(NAV_MODULES.find((module) => module.key === 'client')?.href).toBe('/clients');
    expect(NAV_MODULES.find((module) => module.key === 'agents')?.href).toBe('/agents');
    expect(NAV_MODULES.find((module) => module.key === 'approvals')?.href).toBe('/approvals');
    expect(NAV_MODULES.find((module) => module.key === 'assets')?.href).toBe('/assets');
    expect(NAV_MODULES.find((module) => module.key === 'creative')?.href).toBe('/studio');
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

  it('lists the overview and its recommendations only for a holder of insights.read', () => {
    const office = (me: Me) => navigationFor(me).find((module) => module.key === 'office')!.children!.map((child) => child.label);
    expect(office(makeMe({ global_permissions: ['insights.read'] }))).toEqual(['Tasks', 'Ringkasan & Rekomendasi']);
    // The Administrator and the Auditor read evaluations, not the Owner's figures.
    expect(office(makeMe({ global_permissions: ['agent_evals.read', 'audit.read'] }))).toEqual(['Tasks']);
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

  it('links the Creative Studio only for users who may read creative projects in a unit', () => {
    const studio = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'creative');
      return entry?.locked ? 'locked' : entry?.href;
    };
    expect(studio(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['creative.read'])] }))).toBe(
      '/studio',
    );
    expect(studio(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['assets.read'])] }))).toBe('locked');
    expect(studio(makeMe({ global_permissions: ['creative.read'], business_units: [] }))).toBe('locked');
    expect(studio(null)).toBe('locked');
  });

  it('links the Asset Library only for users who may read assets in a unit', () => {
    const assets = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'assets');
      return entry?.locked ? 'locked' : entry?.href;
    };
    expect(assets(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['assets.read'])] }))).toBe('/assets');
    expect(assets(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['tasks.read'])] }))).toBe('locked');
    expect(assets(makeMe({ global_permissions: ['assets.read'], business_units: [] }))).toBe('locked');
    expect(assets(null)).toBe('locked');
  });

  it('links the Phase 1 modules only for users who may open them', () => {
    const hrefs = (me: Me | null) =>
      Object.fromEntries(
        navigationFor(me)
          .filter((module) => module.key === 'agents' || module.key === 'approvals')
          .map((module) => [module.key, module.locked ? 'locked' : module.href]),
      );
    const agentUser = makeMe({
      global_permissions: [],
      business_units: [unit(BU.kopi, ['agents.read', 'approvals.read'])],
    });
    expect(hrefs(agentUser)).toEqual({ agents: '/agents', approvals: '/approvals' });
    const taskOnly = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['tasks.read'])] });
    expect(hrefs(taskOnly)).toEqual({ agents: 'locked', approvals: 'locked' });
    expect(hrefs(null)).toEqual({ agents: 'locked', approvals: 'locked' });
    // Only unit entries count: /me lists the unit permissions of a global grant under every unit.
    const globalOnly = makeMe({ global_permissions: ['agents.read', 'approvals.read'], business_units: [] });
    expect(hrefs(globalOnly)).toEqual({ agents: 'locked', approvals: 'locked' });
  });

  it('shows Evaluasi AI under agents to those who may read evaluations everywhere', () => {
    const agents = (me: Me) => (navigationFor(me).find((module) => module.key === 'agents')?.children ?? []).map((child) => child.href);
    const reader = ['agents.read'];
    expect(agents(makeMe({ global_permissions: ['agent_evals.read'], business_units: [unit(BU.stock, reader)] }))).toEqual(['/agents/evals']);
    expect(agents(makeMe({ global_permissions: [], business_units: [unit(BU.stock, [...reader, 'agent_evals.read'])] }))).toEqual([]);
  });

  it('shows Otomatisasi under agents to those who may see automations', () => {
    const agents = (me: Me) => (navigationFor(me).find((module) => module.key === 'agents')?.children ?? []).map((child) => child.href);
    const units = [unit(BU.stock, ['agents.read'])];
    expect(agents(makeMe({ global_permissions: ['automations.read'], business_units: units }))).toEqual(['/agents/automations']);
    expect(agents(makeMe({ global_permissions: ['automations.stop'], business_units: units }))).toEqual([]);
  });

  it('links the Stock module only for holders of stock.read or stock.royalties.read in a STOCK_VIDEO unit', () => {
    const stock = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'stock');
      return entry?.locked ? 'locked' : { href: entry?.href, children: (entry?.children ?? []).map((child) => child.href) };
    };
    const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.read', 'stock.edit'])] });
    expect(stock(operator)).toEqual({ href: '/stock', children: ['/stock/videos', '/stock/ideas', '/stock/items'] });
    // Finance reads royalties only: the module opens with the royalty and report links, not the catalogue.
    const finance = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.royalties.read', 'stock.royalties.approve'])] });
    expect(stock(finance)).toEqual({ href: '/stock', children: ['/stock/royalties', '/stock/reports'] });
    const both = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.read', 'stock.royalties.read'])] });
    expect(stock(both)).toEqual({ href: '/stock', children: ['/stock/videos', '/stock/ideas', '/stock/items', '/stock/royalties', '/stock/reports'] });
    // A Creative Operator holds no stock permission.
    const creative = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['creative.read', 'assets.read'])] });
    expect(stock(creative)).toBe('locked');
    // Stock data lives only in STOCK_VIDEO units: a stock role granted in another unit opens nothing.
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['stock.read', 'stock.royalties.read'])] });
    expect(stock(elsewhere)).toBe('locked');
    expect(stock(makeMe({ global_permissions: ['stock.read'], business_units: [] }))).toBe('locked');
    expect(stock(null)).toBe('locked');
  });

  it('opens Marketing for who reads the calendar of a unit that publishes, and nobody else', () => {
    const marketing = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'marketing');
      return entry?.locked ? 'locked' : { href: entry?.href, children: (entry?.children ?? []).map((child) => child.href) };
    };
    const shown = { href: '/marketing', children: ['/publications'] };
    const kopi = { href: '/marketing', children: ['/marketing/campaigns', '/publications', '/marketing/brand-voice'] };
    const of = (...units: Me['business_units']) => makeMe({ global_permissions: [], business_units: units });
    expect(marketing(of(unit(BU.stock, ['stock.read'])))).toEqual(shown);
    expect(marketing(of(unit(BU.kopi, ['marketing.read'])))).toEqual(kopi);
    // Each unit has its own permission for it, and client work has no calendar.
    expect(marketing(of(unit(BU.stock, ['marketing.read']), unit(BU.kopi, ['stock.read'])))).toBe('locked');
    expect(marketing(of(unit(BU.client, ['marketing.read', 'stock.read'])))).toBe('locked');
    expect(marketing(makeMe({ global_permissions: ['marketing.read', 'stock.read'], business_units: [] }))).toBe('locked');
    expect(marketing(null)).toBe('locked');
    // Finance records what campaigns cost and has no calendar.
    const finance = navigationFor(of(unit(BU.kopi, ['marketing.costs.read']))).find((module) => module.key === 'marketing');
    expect(finance?.locked).toBe(true);
    expect(finance?.children?.map((child) => child.href)).toEqual(['/marketing/campaigns']);
  });

  it('opens the Kopi menus each role needs in a KOPI_RETAIL unit, and none elsewhere', () => {
    const kopi = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'kopi');
      return entry?.locked ? 'locked' : (entry?.children ?? []).map((child) => child.href);
    };
    const kasir = makeMe({
      global_permissions: [],
      business_units: [unit(BU.kopi, ['kopi.catalog.read', 'kopi.inventory.record', 'kopi.orders.read', 'kopi.cash.record'])],
    });
    // Reading orders lists the orders and refunds; only kopi.orders.manage opens the cashier screen.
    expect(kopi(kasir)).toEqual([
      '/kopi/orders',
      '/kopi/customers',
      '/kopi/refunds',
      '/kopi/products',
      '/kopi/items',
      '/kopi/receipts',
      '/kopi/production',
      '/kopi/stock-counts',
      '/kopi/waste',
      '/kopi/cash',
    ]);
    const finance = makeMe({
      global_permissions: [],
      business_units: [unit(BU.kopi, ['kopi.catalog.read', 'kopi.costs.read', 'kopi.inventory.approve', 'kopi.reports.read'])],
    });
    expect(kopi(finance)).toEqual(['/kopi/products', '/kopi/items', '/kopi/stock-counts', '/kopi/reports']);
    const administrator = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.catalog.read'])] });
    expect(kopi(administrator)).toEqual(['/kopi/products', '/kopi/items']);
    const manager = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.catalog.read', 'kopi.catalog.manage'])] });
    expect(kopi(manager)).toContain('/kopi/settings');
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['kopi.catalog.read', 'kopi.inventory.record'])] });
    expect(kopi(elsewhere)).toBe('locked');
    expect(kopi(null)).toBe('locked');
  });

  it('lists the marketplace settings only for stock.platforms.manage in a STOCK_VIDEO unit', () => {
    const owner = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.read', 'stock.platforms.manage'])] });
    expect(childHrefs(owner)).toContain('/settings/stock-platforms');
    const operator = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.read', 'stock.edit'])] });
    expect(childHrefs(operator)).not.toContain('/settings/stock-platforms');
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['stock.platforms.manage'])] });
    expect(childHrefs(elsewhere)).not.toContain('/settings/stock-platforms');
  });

  it('links the Klien module and its projects for clients.summary.read in a CLIENT_SERVICES unit, quotes only for clients.read', () => {
    const client = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'client');
      return entry?.locked ? 'locked' : { href: entry?.href, children: (entry?.children ?? []).map((child) => child.href) };
    };
    // The Administrator holds the names-only summary: the client list, never quotes or money.
    const administrator = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['clients.summary.read'])] });
    expect(client(administrator)).toEqual({ href: '/clients', children: ['/clients/projects'] });
    const sales = makeMe({
      global_permissions: [],
      business_units: [unit(BU.client, ['clients.summary.read', 'clients.read', 'clients.edit', 'clients.quotes.edit'])],
    });
    expect(client(sales)).toEqual({ href: '/clients', children: ['/clients/projects', '/clients/quotes'] });
    // Client data lives only in CLIENT_SERVICES units.
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['clients.summary.read', 'clients.read'])] });
    expect(client(elsewhere)).toBe('locked');
    expect(client(makeMe({ global_permissions: ['clients.summary.read'], business_units: [] }))).toBe('locked');
    expect(client(null)).toBe('locked');
  });

  it('links invoices, payments and refunds for clients.invoices.read and reports for clients.reports.read', () => {
    const client = (me: Me | null) =>
      (navigationFor(me).find((module) => module.key === 'client')?.children ?? []).map((child) => child.href);
    const sales = makeMe({
      global_permissions: [],
      business_units: [unit(BU.client, ['clients.summary.read', 'clients.read', 'clients.invoices.read', 'clients.payments.record'])],
    });
    expect(client(sales)).toEqual(['/clients/projects', '/clients/quotes', '/clients/invoices', '/clients/payments', '/clients/refunds']);
    const finance = makeMe({
      global_permissions: [],
      business_units: [unit(BU.client, ['clients.summary.read', 'clients.read', 'clients.invoices.read', 'clients.reports.read'])],
    });
    expect(client(finance)).toEqual([
      '/clients/projects',
      '/clients/quotes',
      '/clients/invoices',
      '/clients/payments',
      '/clients/refunds',
      '/clients/reports',
    ]);
    const elsewhere = makeMe({
      global_permissions: [],
      business_units: [unit(BU.client, ['clients.summary.read']), unit(BU.stock, ['clients.invoices.read', 'clients.reports.read'])],
    });
    expect(client(elsewhere)).toEqual(['/clients/projects']);
  });

  it('lists the client settings only for clients.rate_card.manage in a CLIENT_SERVICES unit', () => {
    const owner = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['clients.read', 'clients.rate_card.manage'])] });
    expect(childHrefs(owner)).toContain('/clients/settings');
    const sales = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['clients.read', 'clients.quotes.edit'])] });
    expect(childHrefs(sales)).not.toContain('/clients/settings');
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['clients.rate_card.manage'])] });
    expect(childHrefs(elsewhere)).not.toContain('/clients/settings');
  });

  it('links the Kopi module for kopi.catalog.read in a KOPI_RETAIL unit, with each page for its permission', () => {
    const kopi = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'kopi');
      return entry?.locked ? 'locked' : { href: entry?.href, children: (entry?.children ?? []).map((child) => child.href) };
    };
    const sales = makeMe({
      global_permissions: [],
      business_units: [
        unit(BU.kopi, ['kopi.catalog.read', 'kopi.inventory.record', 'kopi.orders.read', 'kopi.orders.manage', 'kopi.cash.record']),
      ],
    });
    // Sales/CS sells at the cashier screen, records stock and the drawer, but does not see the Kopi settings,
    // the day close or the reports.
    expect(kopi(sales)).toEqual({
      href: '/kopi',
      children: [
        '/kopi/kasir',
        '/kopi/orders',
        '/kopi/customers',
        '/kopi/refunds',
        '/kopi/products',
        '/kopi/items',
        '/kopi/receipts',
        '/kopi/production',
        '/kopi/stock-counts',
        '/kopi/waste',
        '/kopi/cash',
      ],
    });
    const finance = makeMe({
      global_permissions: [],
      business_units: [
        unit(BU.kopi, ['kopi.catalog.read', 'kopi.costs.read', 'kopi.inventory.approve', 'kopi.orders.read', 'kopi.refunds.request', 'kopi.reports.read']),
      ],
    });
    // Finance reads orders and asks for refunds, but takes no order.
    expect(kopi(finance)).toEqual({
      href: '/kopi',
      children: ['/kopi/orders', '/kopi/customers', '/kopi/refunds', '/kopi/products', '/kopi/items', '/kopi/stock-counts', '/kopi/reports'],
    });
    // The Administrator (and Marketing, Viewer) only read the catalogue.
    const administrator = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.catalog.read'])] });
    expect(kopi(administrator)).toEqual({ href: '/kopi', children: ['/kopi/products', '/kopi/items'] });
    const owner = makeMe({
      global_permissions: [],
      business_units: [
        unit(BU.kopi, [
          'kopi.catalog.read',
          'kopi.catalog.manage',
          'kopi.inventory.record',
          'kopi.inventory.approve',
          'kopi.orders.read',
          'kopi.orders.manage',
        ]),
      ],
    });
    expect(kopi(owner)).toEqual({
      href: '/kopi',
      children: [
        '/kopi/kasir',
        '/kopi/orders',
        '/kopi/customers',
        '/kopi/refunds',
        '/kopi/products',
        '/kopi/items',
        '/kopi/receipts',
        '/kopi/production',
        '/kopi/stock-counts',
        '/kopi/waste',
        '/kopi/settings',
      ],
    });
    // Kopi data lives only in KOPI_RETAIL units.
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['kopi.catalog.read', 'kopi.catalog.manage'])] });
    expect(kopi(elsewhere)).toBe('locked');
    expect(kopi(makeMe({ global_permissions: ['kopi.catalog.read'], business_units: [] }))).toBe('locked');
    expect(kopi(null)).toBe('locked');
  });

  it('makes Orders & Customers a shortcut to the Kopi orders for kopi.orders.read in a KOPI_RETAIL unit', () => {
    const orders = (me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === 'orders');
      return entry?.locked ? 'locked' : entry?.href;
    };
    expect(NAV_MODULES.find((module) => module.key === 'orders')?.href).toBe('/kopi/orders');
    expect(orders(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.orders.read'])] }))).toBe('/kopi/orders');
    expect(orders(makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.catalog.read'])] }))).toBe('locked');
    expect(orders(makeMe({ global_permissions: [], business_units: [unit(BU.client, ['kopi.orders.read'])] }))).toBe('locked');
    expect(orders(null)).toBe('locked');
  });

  it('opens Sales & Finance for who reads finance in any unit, and makes Reports a shortcut to the Kopi reports', () => {
    const shortcut = (key: string, me: Me | null) => {
      const entry = navigationFor(me).find((module) => module.key === key);
      return entry?.locked ? 'locked' : entry?.href;
    };
    expect(NAV_MODULES.find((module) => module.key === 'finance')?.href).toBe('/finance');
    expect(NAV_MODULES.find((module) => module.key === 'reports')?.href).toBe('/kopi/reports');
    const finance = makeMe({
      global_permissions: [],
      business_units: [unit(BU.kopi, ['finance.read', 'kopi.catalog.read', 'kopi.cash.record', 'kopi.dayclose.manage', 'kopi.payouts.record', 'kopi.reports.read'])],
    });
    expect(shortcut('finance', finance)).toBe('/finance');
    expect(shortcut('finance', makeMe({ global_permissions: [], business_units: [unit(BU.client, ['finance.read'])] }))).toBe('/finance');
    expect(shortcut('reports', finance)).toBe('/kopi/reports');
    const entry = navigationFor(finance).find((module) => module.key === 'kopi');
    expect((entry?.children ?? []).map((child) => child.href)).toEqual([
      '/kopi/products',
      '/kopi/items',
      '/kopi/cash',
      '/kopi/day-close',
      '/kopi/payouts',
      '/kopi/reports',
    ]);
    // The cashier records the drawer but reads neither finance nor the reports.
    const kasir = makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.catalog.read', 'kopi.cash.record'])] });
    expect(shortcut('finance', kasir)).toBe('locked');
    expect(shortcut('reports', kasir)).toBe('locked');
    const elsewhere = makeMe({ global_permissions: [], business_units: [unit(BU.client, ['kopi.dayclose.manage', 'kopi.reports.read'])] });
    expect(shortcut('finance', elsewhere)).toBe('locked');
    expect(shortcut('reports', elsewhere)).toBe('locked');
  });

  it('does not mutate the module definitions', () => {
    const before = JSON.stringify(NAV_MODULES);
    navigationFor(makeMe({ global_permissions: [], business_units: [] }));
    expect(JSON.stringify(NAV_MODULES)).toBe(before);
  });
});
