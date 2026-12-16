/**
 * What an answer changed when the Executive wrote it again after a second
 * look (`second_look`), shown inside the new answer only where it matters:
 * a fact it got wrong. A date, time, number or amount swapped for another
 * in the same spot shows the old one crossed out (`~~…~~`) just before the
 * new one. Rewording, new sentences and dropped ones show nothing: the new
 * answer reads clean, and the chat puts an "Edited" pill under it.
 */

// Word pairs compared at most (the table's size); past it, nothing marked.
const MAX_CELLS = 2_500_000;
// Longer than this, either answer is shown clean without comparing.
const MAX_CHARS = 60_000;
// Past this share of words changed, the answer counts as rewritten.
const REWRITTEN_SHARE = 0.5;
// A swap longer than this, either side, is rewording, not a fact fixed.
const MAX_SWAP_WORDS = 4;

interface Word {
  // The blank space before the word, as it stood.
  space: string;
  word: string;
  // The word compared: no case, no edge punctuation or bold marks, so
  // "Both" is "both" and "pm," is "pm.".
  key: string;
  // Code or a link: never marked, never split.
  whole: boolean;
  // A date, time, number or amount.
  fact: boolean;
}

type Kind = "same" | "del" | "ins";

interface Op {
  kind: Kind;
  word: Word;
}

// Short forms that are also everyday words (may, sat, sun, wed, mar) are
// left out: next to a date's number, the number is the fact.
const MONTHS = "jan|january|feb|february|march|apr|april|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december";
const DAYS = "mon|monday|tue|tues|tuesday|wednesday|thu|thur|thurs|thursday|fri|friday|saturday|sunday|today|tomorrow|yesterday|tonight|noon|midnight";
const FACT_WORD = new RegExp(`^(?:${MONTHS}|${DAYS})$`);

function keyOf(word: string): string {
  // A sign before a number stays (-$200 is not $200); case goes (3PM is
  // 3pm), and a month or day is its short name (December is Dec).
  const key = word
    .toLowerCase()
    .replace(/^(?:(?![-+\u2212][\d$€£])[^\p{L}\p{N}$€£])+/u, "")
    .replace(/[^\p{L}\p{N}%]+$/u, "");
  return FACT_WORD.test(key) && key.length > 3 && !/^(today|tomorrow|yesterday|tonight|noon|midnight)$/.test(key) ? key.slice(0, 3) : key;
}

/** A date, time, number or amount. */
function isFact(word: string): boolean {
  const plain = word.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");
  return /\d/.test(plain) || FACT_WORD.test(plain);
}

/** Where code and links sit: a word in one is never marked. */
function codeAndLinks(text: string): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  // Code blocks, line by line: a fence at any indent (a block inside a list
  // item), and a block indented four spaces after a blank line.
  let pos = 0;
  let fence = "";
  let blankBefore = true;
  let indented = false;
  for (const line of text.split("\n")) {
    const end = pos + line.length;
    const open = /^[ \t]*(`{3,}|~{3,})/.exec(line)?.[1];
    if (fence) {
      out.push([pos, end]);
      if (open && open[0] === fence[0] && open.length >= fence.length && !line.trim().slice(open.length).trim()) fence = "";
    } else if (open) {
      fence = open;
      out.push([pos, end]);
    } else if (line.trim() && /^( {4,}|\t)/.test(line) && (blankBefore || indented)) {
      indented = true;
      out.push([pos, end]);
    } else if (line.trim()) {
      indented = false;
    }
    blankBefore = !line.trim();
    pos = end + 1;
  }
  // Code spans, links (with or without a title) and <autolinks>.
  const inline = /`+[^`\n]*`+|!?\[[^\]\n]*\]\([^)\n]*\)|<[^>\s]+>/g;
  let m: RegExpExecArray | null;
  while ((m = inline.exec(text)) !== null) out.push([m.index, m.index + m[0].length]);
  return out;
}

function words(text: string): Word[] {
  // Each word, with the space since the last one: one pass, no backtracking.
  const out: Word[] = [];
  // Each character in code or a link, marked once: one pass, however many.
  const kept = new Uint8Array(text.length);
  for (const [a, b] of codeAndLinks(text)) kept.fill(1, a, b);
  const re = /\S+/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    const space = text.slice(last, m.index);
    const from = m.index;
    last = from + m[0].length;
    const word = m[0];
    // Code, a link, or a web or email address (which the chat turns into a
    // link): crossing one out would leave a live link to the wrong place,
    // or marks shown as their own characters.
    const whole = kept.subarray(from, last).includes(1) || /:\/\/|^<?www\.|^<?mailto:|@/i.test(word);
    // A list item's number at the start of a line is not a fact.
    const listNumber = /^\d+[.)]$/.test(word) && (out.length === 0 || space.includes("\n"));
    const key = whole ? word : listNumber ? `#${word}` : keyOf(word);
    out.push({ space, word, key, whole: whole || listNumber, fact: !whole && !listNumber && isFact(word) });
  }
  return out;
}

function diff(a: Word[], b: Word[]): Op[] | null {
  const n = a.length;
  const m = b.length;
  if (n * m > MAX_CELLS) return null;
  // lcs[i * w + j]: longest common run of a[i:] and b[j:], one flat table.
  const w = m + 1;
  const lcs = new Uint32Array((n + 1) * w);
  const at = (i: number, j: number): number => lcs[i * w + j] ?? 0;
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i * w + j] = a[i]?.key === b[j]?.key ? at(i + 1, j + 1) + 1 : Math.max(at(i + 1, j), at(i, j + 1));
    }
  }
  const ops: Op[] = [];
  const push = (kind: Kind, x: Word | undefined) => {
    if (x) ops.push({ kind, word: x });
  };
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i]?.key === b[j]?.key) {
      push("same", b[j]);
      i++;
      j++;
    } else if (at(i + 1, j) >= at(i, j + 1)) {
      push("del", a[i++]);
    } else {
      push("ins", b[j++]);
    }
  }
  while (i < n) push("del", a[i++]);
  while (j < m) push("ins", b[j++]);
  return ops;
}

/** One fact swapped for another: short on both sides, a fact on both, on
 * one line, and nothing in it that can't be marked. */
function factSwap(old: Word[], now: Word[]): boolean {
  if (!old.length || !now.length) return false;
  if (old.length > MAX_SWAP_WORDS || now.length > MAX_SWAP_WORDS) return false;
  // Code, a link, or a table cell's pipes: never marked.
  if ([...old, ...now].some((x) => x.whole || !x.key || x.word.includes("|"))) return false;
  // A *, _ or ~ inside a word (3~5, 2*3): crossing it out would mangle it.
  if (old.some((x) => /[*_~]/.test(x.word.replace(/^[*_~]+|[*_~]+$/g, "")))) return false;
  if (old.slice(1).some((x) => x.space.includes("\n"))) return false;
  // The same fact written another way (3PM and 3 pm): not a change.
  // Also the same: a thousands comma ($1,000 and $1000), a whole hour's
  // ":00" (3:00pm and 3pm) and no cents (".00": $5.00 and $5).
  const plain = (ws: Word[]) =>
    ws
      .map((x) => x.key)
      .join("")
      .replace(/(\d),(?=\d{3}(?!\d))/g, "$1")
      .replace(/(\d)[:.]00(?!\d)/g, "$1");
  if (plain(old) === plain(now)) return false;
  // Only the fact changed: the words around it agree ("at 3pm" and "at
  // 4pm", not "is at 3pm" and "moved to 4pm").
  const rest = (ws: Word[]) => ws.filter((x) => !x.fact).map((x) => x.key).join(" ");
  if (rest(old) !== rest(now)) return false;
  return old.some((x) => x.fact) && now.some((x) => x.fact);
}

/** The old fact as plain words, ready to cross out. */
function crossed(old: Word[]): string {
  const text = old
    .map((x) => x.word.replace(/[*_~]/g, ""))
    .join(" ")
    .replace(/^(?:(?![-+\u2212][\d$€£])[^\p{L}\p{N}$€£])+/u, "")
    .replace(/[^\p{L}\p{N}%]+$/u, "");
  return text ? `~~${text}~~ ` : "";
}

/** The new answer, with a fact it got wrong the first time crossed out
 * next to the right one. */
export function changesMarkdown(before: string, after: string): string {
  if (before.length > MAX_CHARS || after.length > MAX_CHARS) return after;
  const ops = diff(words(before), words(after));
  if (!ops) return after;
  // Mostly written again: its runs pair up by chance, so nothing is marked.
  // A word swapped counts once; a short answer is never "rewritten".
  const dels = ops.filter((o) => o.kind === "del").length;
  const ins = ops.filter((o) => o.kind === "ins").length;
  const total = Math.max(dels, ins) + ops.filter((o) => o.kind === "same").length;
  if (total >= 10 && Math.max(dels, ins) / total > REWRITTEN_SHARE) return after;
  let out = "";
  let k = 0;
  while (k < ops.length) {
    const op = ops[k];
    if (!op) break;
    if (op.kind === "same") {
      out += op.word.space + op.word.word;
      k++;
      continue;
    }
    // One change: the words taken out and the ones put in their place.
    const old: Word[] = [];
    const now: Word[] = [];
    for (let next = ops[k]; next && next.kind !== "same"; next = ops[++k]) {
      (next.kind === "del" ? old : now).push(next.word);
    }
    now.forEach((x, i) => {
      const mark = i === 0 && factSwap(old, now) ? crossed(old) : "";
      out += x.space + mark + x.word;
    });
  }
  // Blank space after the last word, as the new answer has it.
  return out + after.slice(after.trimEnd().length);
}
