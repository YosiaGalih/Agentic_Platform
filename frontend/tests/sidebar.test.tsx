import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { NavList } from '@/components/Sidebar';

import { ASSET_ID, BU, makeMe, MEDIA_VIEWER_PERMISSIONS, unit } from './fixtures';

const pathname = vi.hoisted(() => ({ current: '/' }));

vi.mock('next/navigation', () => ({
  usePathname: () => pathname.current,
}));

afterEach(() => {
  pathname.current = '/';
});

/** The element that stands for a module without a link (a span with aria-disabled). */
function disabledEntry(label: string): HTMLElement {
  const entry = screen.getByText(label).closest('[aria-disabled="true"]');
  if (!(entry instanceof HTMLElement)) {
    throw new Error(`${label} is not a disabled entry`);
  }
  return entry;
}

describe('Sidebar modules in Phase 8', () => {
  it('says that the Knowledge Base is not scheduled, and locks Sales & Finance for a reader without the Kopi day close', () => {
    render(<NavList me={makeMe()} />);

    expect(disabledEntry('Knowledge Base')).toHaveAttribute('title', 'Belum terjadwal di roadmap');
    expect(disabledEntry('Knowledge Base')).toHaveTextContent('Belum terjadwal');
    expect(disabledEntry('Sales & Finance')).toHaveAttribute('title', 'Anda tidak memiliki akses ke modul ini');
  });

  it('links Sales & Finance to its own pages and Reports & Analytics to the Kopi reports for Finance', () => {
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['finance.read', 'kopi.catalog.read', 'kopi.dayclose.manage', 'kopi.reports.read'])] })} />);

    expect(screen.getByRole('link', { name: 'Sales & Finance' })).toHaveAttribute('href', '/finance');
    for (const [name, href] of [['Biaya & Tagihan', '/finance/expenses'], ['Piutang', '/finance/receivables'], ['Arus Kas', '/finance/cash-flow']] as const) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
    }
    expect(screen.getByRole('link', { name: 'Reports & Analytics' })).toHaveAttribute('href', '/kopi/reports');
    expect(screen.getByRole('link', { name: 'Tutup Hari' })).toHaveAttribute('href', '/kopi/day-close');
    expect(screen.getByRole('link', { name: 'Laporan Kopi' })).toHaveAttribute('href', '/kopi/reports');
  });

  it('links the Kopi module and its catalogue pages for a catalogue reader', () => {
    pathname.current = '/kopi/items';
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.kopi, ['kopi.catalog.read'])] })} />);

    expect(screen.getByRole('link', { name: 'KOPI BUKA TUTUP' })).toHaveAttribute('href', '/kopi');
    expect(screen.getByRole('link', { name: 'Bahan & Stok' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('link', { name: 'Produk & Harga' })).toHaveAttribute('href', '/kopi/products');
    expect(screen.queryByRole('link', { name: 'Pembelian' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Pengaturan Kopi' })).not.toBeInTheDocument();
  });

  it('links the Klien module without quotes for a names-only reader', () => {
    pathname.current = '/clients';
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.client, ['clients.summary.read'])] })} />);

    const link = screen.getByRole('link', { name: 'Klien' });
    expect(link).toHaveAttribute('href', '/clients');
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('link', { name: 'Penawaran' })).not.toBeInTheDocument();
  });

  it('links the Stock module and its catalogue for a stock reader', () => {
    pathname.current = '/stock/items/7d1f5c1e-3c55-4d3c-9a43-6f0b1f4e2a10';
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.stock, ['stock.read'])] })} />);

    expect(screen.getByRole('link', { name: 'Stock Video Business' })).toHaveAttribute('href', '/stock');
    expect(screen.getByRole('link', { name: 'Ide' })).toHaveAttribute('href', '/stock/ideas');
    const items = screen.getByRole('link', { name: 'Katalog item' });
    expect(items).toHaveAttribute('href', '/stock/items');
    expect(items).toHaveAttribute('aria-current', 'page');
  });

  it('gives a Creative Operator no Stock link', () => {
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.stock, MEDIA_VIEWER_PERMISSIONS)] })} />);

    expect(screen.queryByRole('link', { name: 'Stock Video Business' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Katalog item' })).not.toBeInTheDocument();
    expect(disabledEntry('Stock Video Business')).toHaveAttribute('title', 'Anda tidak memiliki akses ke modul ini');
  });

  it('links the Creative Studio for a reader and marks it current on a project page', () => {
    pathname.current = '/studio/7d1f5c1e-3c55-4d3c-9a43-6f0b1f4e2a10';
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.kopi, MEDIA_VIEWER_PERMISSIONS)] })} />);

    const link = screen.getByRole('link', { name: 'Creative Studio' });
    expect(link).toHaveAttribute('href', '/studio');
    expect(link).toHaveAttribute('aria-current', 'page');
  });

  it('lists the Creative Studio without a link for a user who may not read creative projects', () => {
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.kopi)] })} />);

    expect(screen.queryByRole('link', { name: 'Creative Studio' })).not.toBeInTheDocument();
    expect(disabledEntry('Creative Studio')).toHaveAttribute('title', 'Anda tidak memiliki akses ke modul ini');
  });

  it('does not invent a phase for the Knowledge Base', () => {
    render(<NavList me={makeMe()} />);

    const entry = disabledEntry('Knowledge Base');
    expect(entry).toHaveAttribute('title', 'Belum terjadwal di roadmap');
    expect(entry).toHaveTextContent('Belum terjadwal');
    expect(entry).not.toHaveTextContent(/Phase \d/);
  });

  it('links the Asset Library for a reader and marks it current on an asset page', () => {
    pathname.current = `/assets/${ASSET_ID}`;
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.kopi, MEDIA_VIEWER_PERMISSIONS)] })} />);

    const link = screen.getByRole('link', { name: 'Asset Library' });
    expect(link).toHaveAttribute('href', '/assets');
    expect(link).toHaveAttribute('aria-current', 'page');
  });

  it('lists the Asset Library without a link for a user who may not read assets', () => {
    render(<NavList me={makeMe({ global_permissions: [], business_units: [unit(BU.kopi)] })} />);

    expect(screen.queryByRole('link', { name: 'Asset Library' })).not.toBeInTheDocument();
    expect(disabledEntry('Asset Library')).toHaveAttribute('title', 'Anda tidak memiliki akses ke modul ini');
  });
});
