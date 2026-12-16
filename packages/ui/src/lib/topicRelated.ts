// What else the Executive keeps that is about one topic page: the facts,
// decisions, figures and notes whose words name the page. Each kind keeps
// its own store and route; this only picks, on the page, the rows the
// signed-in person can already read that mention it. Kept free of React so
// scripts/topicRelated.test.mjs runs it under plain node.

/** Words that never make two things the same topic on their own. */
const COMMON = new Set([
  "a", "an", "and", "the", "of", "for", "to", "in", "on", "at", "by", "with", "from", "about", "into",
  "our", "my", "your", "their", "his", "her", "its", "we", "you", "me", "i", "it", "this", "that",
  "new", "old", "next", "last", "first", "company", "project", "team", "work", "plan", "trip", "page",
  "llc", "inc", "ltd", "corp", "co",
]);

/** One word as it is compared: lower case, without a trailing "'s" or "'" or plural "s". */
function stem(word: string): string {
  let w = word.toLowerCase().replace(/'s?$/, "");
  if (w.length > 4 && w.endsWith("ies")) w = `${w.slice(0, -3)}y`;
  else if (w.length > 3 && w.endsWith("s") && !w.endsWith("ss")) w = w.slice(0, -1);
  return w;
}

function tokens(text: string): string[] {
  return (text.match(/[\p{L}\p{N}][\p{L}\p{N}'’]*/gu) ?? []).map((w) => w.replace(/’/g, "'").toLowerCase());
}

function words(text: string): string[] {
  return tokens(text).map(stem);
}

/** The words of a page's name that can say a line is about it: not common
 *  words, and at least three characters (or a number such as a year). */
export function nameWords(title: string): string[] {
  const out: string[] = [];
  for (const raw of tokens(title)) {
    // Common words are checked as written, before stemming ("this" is not "thi").
    if (COMMON.has(raw.replace(/'s$/, "")) || COMMON.has(stem(raw))) continue;
    const w = stem(raw);
    if (w.length < 3 && !/^\d+$/.test(w)) continue;
    if (!out.includes(w)) out.push(w);
  }
  return out;
}

/** Whether ``text`` is about the page named by ``name`` (its ``nameWords``):
 *  every name word when the name has one or two, else at least two of them. */
export function mentions(text: string, name: string[]): boolean {
  if (name.length === 0) return false;
  const have = new Set(words(text));
  const hits = name.filter((w) => have.has(w)).length;
  return name.length <= 2 ? hits === name.length : hits >= 2;
}

/** The items of ``rows`` whose text (``textOf``) is about the page titled ``title``. */
export function aboutPage<T>(rows: readonly T[], title: string, textOf: (row: T) => string): T[] {
  const name = nameWords(title);
  return rows.filter((r) => mentions(textOf(r), name));
}
