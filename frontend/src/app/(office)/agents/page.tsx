import type { Metadata } from 'next';

import { AgentsView } from '@/components/agents/AgentsView';

export const metadata: Metadata = { title: 'AI Agents Office — KOPI BUKA TUTUP' };

export default function Page() {
  return <AgentsView />;
}
