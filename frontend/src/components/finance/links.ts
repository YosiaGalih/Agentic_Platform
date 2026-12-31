export const linkClass = 'text-violet-300 underline underline-offset-2 hover:text-white';

/** The costs of a unit, or of the whole company (`unit` is `company`). */
export const costsHref = (query: { month?: string; unit: string; view?: 'WAITING' }) =>
  `/finance/expenses?${new URLSearchParams(Object.entries(query).filter((entry): entry is [string, string] => entry[1] !== undefined)).toString()}`;
