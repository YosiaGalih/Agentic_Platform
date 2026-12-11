import type { ReactNode } from 'react';

import { AppShell } from '@/components/AppShell';
import { SessionProvider } from '@/lib/session';

export default function OfficeLayout({ children }: { children: ReactNode }) {
  return (
    <SessionProvider>
      <AppShell>{children}</AppShell>
    </SessionProvider>
  );
}
