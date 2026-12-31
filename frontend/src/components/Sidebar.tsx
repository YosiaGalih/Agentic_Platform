'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

import { isLive, navigationFor, type NavModule } from '@/lib/nav';
import type { Me } from '@/lib/types';

import { cx, PhaseBadge } from './ui';

function isActive(pathname: string, href: string): boolean {
  if (href === '/') {
    return pathname === '/';
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

/** Why a module has no link: planned for a later phase, not scheduled, or live but its page is not built yet. */
function unavailableTitle(module: NavModule): string {
  if (module.phase === null) {
    return 'Belum terjadwal di roadmap';
  }
  return isLive(module) ? `Sedang dibangun pada Phase ${module.phase}` : `Tersedia pada Phase ${module.phase}`;
}

const linkBase = 'flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm motion-safe:transition-colors';

function ModuleEntry({ module, pathname }: { module: NavModule; pathname: string }) {
  const live = isLive(module);
  return (
    <li>
      {live && module.href ? (
        <Link
          href={module.href}
          aria-current={isActive(pathname, module.href) ? 'page' : undefined}
          className={cx(
            linkBase,
            isActive(pathname, module.href)
              ? 'bg-violet-600/25 font-medium text-white ring-1 ring-inset ring-violet-400/40'
              : 'text-slate-200 hover:bg-white/5 hover:text-white',
          )}
        >
          {module.label}
        </Link>
      ) : live && module.locked && !module.children?.length ? (
        <span
          aria-disabled="true"
          title="Anda tidak memiliki akses ke modul ini"
          className={cx(linkBase, 'cursor-not-allowed text-slate-500')}
        >
          {module.label}
        </span>
      ) : live && module.children ? (
        <span className={cx(linkBase, 'font-medium text-slate-300')}>{module.label}</span>
      ) : (
        <span
          aria-disabled="true"
          title={unavailableTitle(module)}
          className={cx(linkBase, 'cursor-not-allowed text-slate-500')}
        >
          <span>{module.label}</span>
          <PhaseBadge phase={module.phase} />
        </span>
      )}
      {module.children && module.children.length > 0 ? (
        <ul className="mt-1 space-y-1 border-l border-white/10 pl-3 ml-3">
          {module.children.map((child) => (
            <li key={child.key}>
              <Link
                href={child.href}
                aria-current={isActive(pathname, child.href) ? 'page' : undefined}
                className={cx(
                  linkBase,
                  'py-1.5',
                  isActive(pathname, child.href)
                    ? 'bg-violet-600/25 font-medium text-white ring-1 ring-inset ring-violet-400/40'
                    : 'text-slate-300 hover:bg-white/5 hover:text-white',
                )}
              >
                {child.label}
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

export function NavList({ me }: { me: Me }) {
  const pathname = usePathname() ?? '/';
  const modules = navigationFor(me);
  return (
    <nav aria-label="Navigasi utama">
      <ul className="space-y-1">
        {modules.map((module) => (
          <ModuleEntry key={module.key} module={module} pathname={pathname} />
        ))}
      </ul>
    </nav>
  );
}

export function Sidebar({ me }: { me: Me }) {
  return (
    <aside className="hidden w-72 shrink-0 flex-col gap-6 border-r border-white/10 bg-slate-950/50 p-4 md:flex">
      <div className="px-2 pt-2">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-amber-300">Kopi Buka Tutup</p>
        <p className="mt-1 text-lg font-semibold text-white">AI Creative Office</p>
      </div>
      <NavList me={me} />
    </aside>
  );
}
