import type { Metadata } from 'next';

import { ProjectList } from '@/components/studio/ProjectList';

export const metadata: Metadata = { title: 'Creative Studio — KOPI BUKA TUTUP' };

export default function StudioPage() {
  return <ProjectList />;
}
