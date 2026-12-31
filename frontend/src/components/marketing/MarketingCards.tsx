import type { MarketingCards, PostListName } from '@/lib/types';

import { CardLink } from '../kopi/KopiCards';

const CARDS: readonly { key: keyof MarketingCards; label: string; list: PostListName }[] = [
  { key: 'missed', label: 'Kiriman terlewat', list: 'MISSED' },
  { key: 'waiting', label: 'Kiriman menunggu persetujuan', list: 'WAITING' },
  { key: 'online_this_week', label: 'Tayang minggu ini', list: 'ONLINE_THIS_WEEK' },
];

/** The content calendar on the office view (docs/phase-8/DESIGN.md section 9); null for who does not read it. Each card opens the posts it counts. */
export function MarketingCardList({ unitId, name, cards }: { unitId: string; name: string; cards: MarketingCards | null | undefined }) {
  return cards ? (
    <ul className="mt-2 grid gap-2 sm:grid-cols-2" aria-label={`Kalender konten ${name}`}>
      {CARDS.map((card) => (
        <li key={card.key}>
          <CardLink href={`/marketing?view=${card.list}&unit=${unitId}`} testId="marketing-card" label={card.label} value={String(cards[card.key])} />
        </li>
      ))}
    </ul>
  ) : null;
}
