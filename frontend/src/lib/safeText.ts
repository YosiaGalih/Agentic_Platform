import { sanitizeReturnTo } from './returnTo';

/**
 * Rendering helpers for text the UI must show but must not trust: model output (plans, proposed tool
 * arguments), approval payloads and run events. React already escapes markup, so nothing here is about
 * HTML. It is about characters that change how text LOOKS without being visible: bidirectional
 * overrides and isolates can make `run_sql` read as something harmless, zero-width and tag characters can
 * hide instructions, and control characters can break the layout. In review contexts every such
 * character is replaced by a visible marker such as `⟦U+202E⟧`, so what a reviewer reads is what the
 * system will execute.
 */

// Code point ranges revealed by `visibleText`: C0 controls except TAB and LF, DEL and C1 controls, soft
// hyphen, Arabic letter mark, zero-width characters and bidi marks, line/paragraph separators, bidi
// embeddings/overrides, word joiner and invisible operators, bidi isolates, deprecated format characters,
// BOM, interlinear annotations and the Unicode tag block (used for invisible "ASCII smuggling").
// Numeric ranges instead of a regular expression, so no invisible character ever appears in the source.
const HIDDEN_RANGES: ReadonlyArray<readonly [number, number]> = [
  [0x0000, 0x0008],
  [0x000b, 0x001f],
  [0x007f, 0x009f],
  [0x00ad, 0x00ad],
  [0x061c, 0x061c],
  [0x200b, 0x200f],
  [0x2028, 0x202e],
  [0x2060, 0x206f],
  [0xfeff, 0xfeff],
  [0xfff9, 0xfffb],
  [0xe0000, 0xe007f],
];

function isHidden(code: number): boolean {
  return HIDDEN_RANGES.some(([low, high]) => code >= low && code <= high);
}

const JOINER = 0x200d;
/**
 * What an emoji is made of: pictures, their skin tones, and "draw the character before me as a picture". Unicode files
 * some pictures under letters, punctuation or mathematics; backend/app/domains/publishing/text.py has the same list.
 */
const PICTURE = /[\p{So}\u203c\u2049\u2139\u2194\u25fb-\u25fe\u2934\u2935\u3030\u303d]/u;
const PICTURE_PART = /[\p{So}\u203c\u2049\u2139\u2194\u25fb-\u25fe\u2934\u2935\u3030\u303d\u{1f3fb}-\u{1f3ff}\ufe0f]/u;

/** A joiner between two pictures: it makes them one (a family, a job), so there is nothing hidden about it. */
function joinsEmoji(characters: readonly string[], index: number): boolean {
  return PICTURE_PART.test(characters[index - 1] ?? '') && PICTURE.test(characters[index + 1] ?? '');
}

function revealed(characters: readonly string[], index: number): number | null {
  const code = characters[index]?.codePointAt(0) ?? 0;
  return isHidden(code) && !(code === JOINER && joinsEmoji(characters, index)) ? code : null;
}

function marker(code: number): string {
  return `\u27e6U+${code.toString(16).toUpperCase().padStart(4, '0')}\u27e7`;
}

/** Makes every invisible or direction-changing character visible. */
export function visibleText(value: string | null | undefined): string {
  if (!value) {
    return '';
  }
  const characters = Array.from(value);
  return characters
    .map((character, index) => {
      const code = revealed(characters, index);
      return code === null ? character : marker(code);
    })
    .join('');
}

/** Whether the text contains characters that `visibleText` reveals. */
export function hasHiddenCharacters(value: string | null | undefined): boolean {
  const characters = Array.from(value ?? '');
  return characters.some((_, index) => revealed(characters, index) !== null);
}

/** Pretty-printed JSON with hidden characters revealed, for a <pre> block (never for markup). */
export function formatPayload(value: unknown): string {
  let json: string | undefined;
  try {
    json = JSON.stringify(value, null, 2);
  } catch {
    json = undefined;
  }
  return visibleText(json ?? 'null');
}

/**
 * A link target from the server (e.g. a notification's `link_path`) is used only when it is a
 * same-origin relative path; anything else yields null and is rendered without a link.
 */
export function internalHref(path: string | null | undefined): string | null {
  if (typeof path !== 'string' || path.length === 0) {
    return null;
  }
  return sanitizeReturnTo(path) === path ? path : null;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Route parameters are checked before they become part of an API path. */
export function isUuid(value: string | null | undefined): value is string {
  return typeof value === 'string' && UUID.test(value);
}
