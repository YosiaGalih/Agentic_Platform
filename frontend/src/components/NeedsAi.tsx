'use client';

import type { ReactNode } from 'react';

import { useMe } from '@/lib/session';

/** What asks the AI for something, or one sentence where no AI is installed: the API would refuse it after all the typing. */
export function NeedsAi({ children }: { children: ReactNode }) {
  return useMe().ai_installed ? <>{children}</> : <p className="text-sm text-slate-400">AI belum dipasang di server ini. Hubungi yang mengurus server.</p>;
}
