import { visibleText } from '@/lib/safeText';

type Block = { kind: 'heading' | 'text'; text: string } | { kind: 'list'; items: string[] };

/** The text cut into its parts: `# ` begins a heading, `- ` an item of a list. Everything else is left as it is. */
function blocksOf(body: string): Block[] {
  const blocks: Block[] = [];
  let open = false; // whether the next plain line belongs to the text before it
  for (const line of body.split('\n')) {
    const last = blocks.at(-1);
    if (line.startsWith('# ')) {
      blocks.push({ kind: 'heading', text: line.slice(2) });
      open = false;
    } else if (line.startsWith('- ')) {
      if (last?.kind === 'list') {
        last.items.push(line.slice(2));
      } else {
        blocks.push({ kind: 'list', items: [line.slice(2)] });
      }
      open = false;
    } else if (line.trim() === '') {
      open = false;
    } else if (open && last?.kind === 'text') {
      last.text += `\n${line}`;
    } else {
      blocks.push({ kind: 'text', text: line });
      open = true;
    }
  }
  return blocks;
}

/** What people wrote, as text: never as HTML, and addresses in it are not links (docs/phase-9/DESIGN.md section 6). */
export function DocumentText({ body }: { body: string }) {
  return (
    <div className="space-y-3 break-words text-sm leading-relaxed text-slate-200">
      {blocksOf(body).map((block, index) => {
        if (block.kind === 'heading') {
          return (
            <h3 key={index} className="pt-2 text-base font-semibold text-white first:pt-0">
              {visibleText(block.text)}
            </h3>
          );
        }
        if (block.kind === 'list') {
          return (
            <ul key={index} className="list-disc space-y-1 pl-5">
              {block.items.map((item, position) => (
                <li key={position}>{visibleText(item)}</li>
              ))}
            </ul>
          );
        }
        return (
          <p key={index} className="whitespace-pre-wrap">
            {visibleText(block.text)}
          </p>
        );
      })}
    </div>
  );
}
