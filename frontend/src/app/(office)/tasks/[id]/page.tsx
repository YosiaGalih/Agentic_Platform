import type { Metadata } from 'next';

import { TaskDetailView } from '@/components/tasks/TaskDetailView';

export const metadata: Metadata = { title: 'Detail task — KOPI BUKA TUTUP' };

// The id is validated (UUID) by the view before it becomes part of an API path.
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <TaskDetailView taskId={id} />;
}
