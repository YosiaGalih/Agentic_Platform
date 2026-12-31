import { label } from '@/lib/assetFormat';
import { visibleText } from '@/lib/safeText';
import type { Claim } from '@/lib/types';

const KINDS: Record<string, string> = {
  HEALTH: 'Khasiat kesehatan',
  SUPERLATIVE: 'Paling unggul',
  CERTIFIED: 'Sertifikat atau izin',
  OFFER: 'Janji hadiah atau potongan',
};

/** Words a person should read twice before it goes online. Nothing is refused for them (docs/phase-8/DESIGN.md section 6). */
export function Claims({ claims }: { claims: readonly Claim[] }) {
  if (claims.length === 0) {
    return null;
  }
  return (
    <div className="rounded-lg border border-amber-400/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-100" data-testid="claims">
      <p className="font-medium">Baca dua kali: pastikan ini benar dan bisa dibuktikan.</p>
      <ul className="mt-1 list-disc pl-5">
        {claims.map((claim) => (
          <li key={claim.kind}>{`${label(KINDS, claim.kind)}: ${claim.words.map((word) => `“${visibleText(word)}”`).join(', ')}`}</li>
        ))}
      </ul>
    </div>
  );
}
