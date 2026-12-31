export const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** What was typed stays; every other field becomes what somebody else saved meanwhile. */
export function mergeDraft<T extends object>(newest: T, before: T, typed: T): T {
  const kept = Object.entries(typed).filter(([name, value]) => !same(value, before[name as keyof T]));
  return { ...newest, ...Object.fromEntries(kept) };
}
