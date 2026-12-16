// What the chat shows while a turn is running, so that a long turn never
// looks like a frozen cursor. The stream only sends an event when a tool round
// starts (`activity` + `thinking`) and while text is coming in. Between those,
// a specialist fan-out, a workflow or the model thinking can run for minutes
// with no bytes at all. This works out the status line from what has arrived
// so far and how long ago it arrived.

// Text that stops coming in for this long is treated as the Executive working
// on something, not a pause between tokens.
export const STALL_MS = 4000;
// The elapsed-time counter appears once a turn has taken this long, so a
// quick reply isn't cluttered with "· 1s" and a longer one plainly shows it
// is still going.
export const SHOW_ELAPSED_AFTER_MS = 5000;
// Before the first event the line says it is reading the message, then, past
// this, that it is thinking it through.
export const LABEL_WAIT_AFTER_MS = 4000;

// The line's own words for the moments no step names. Never a bare
// "Working…": each says what is happening right now.
export const READING_LABEL = "Reading your message";
export const WRITING_LABEL = "Writing the answer";
export const THINKING_LABEL = "Thinking it through";

// A big decision's review, in the same plain words as any other moment.
const COMMITTEE_LABELS: Record<string, string> = {
  drafting: "Drafting the answer",
  reviewing: "Checking it over",
  finalizing: "Making changes",
};

// What older servers send for a step they can't name.
const UNNAMED = new Set(["Working", "Working on it"]);

// A label as the line shows it: one plain line, no trailing ellipsis (the
// line's own moving dots follow it, and also stand for the end of a label
// the server cut short), and a step nobody named reads as thinking it
// through.
export function plainLabel(label: string | null | undefined, fallback: string = THINKING_LABEL): string {
  const text = (label ?? "").replace(/\s+/g, " ").trim().replace(/(…|\.\.\.)$/, "").trim();
  return !text || UNNAMED.has(text) ? fallback : text;
}

export interface TurnStatusInput {
  isLoading: boolean;
  // Whether any reply text has streamed yet.
  hasText: boolean;
  // A tool round has started (`thinking`) and no text has come in since.
  isConsulting: boolean;
  activityLabel: string | null;
  // Committee review is running; its phase names the line.
  inCommittee: boolean;
  committeePhase?: string | null;
  msSinceTurnStart: number;
  msSinceLastEvent: number;
  // The label to show when work is going on but nothing has named it.
  fallbackLabel: string;
}

export interface TurnStatus {
  show: boolean;
  // What it is doing right now, in plain words.
  label: string | null;
  // e.g. "42s". null until the turn has run SHOW_ELAPSED_AFTER_MS.
  elapsed: string | null;
}

const HIDDEN: TurnStatus = { show: false, label: null, elapsed: null };

export function turnStatus(input: TurnStatusInput): TurnStatus {
  if (!input.isLoading) return HIDDEN;
  const elapsed =
    input.msSinceTurnStart >= SHOW_ELAPSED_AFTER_MS
      ? formatElapsed(input.msSinceTurnStart)
      : null;

  const fallback = plainLabel(input.fallbackLabel);
  if (input.inCommittee) {
    return { show: true, label: COMMITTEE_LABELS[input.committeePhase ?? ""] ?? fallback, elapsed };
  }
  if (input.isConsulting) {
    return { show: true, label: plainLabel(input.activityLabel, fallback), elapsed };
  }
  if (!input.hasText) {
    const label = input.msSinceTurnStart >= LABEL_WAIT_AFTER_MS ? fallback : READING_LABEL;
    return { show: true, label, elapsed };
  }
  // Text is on screen: stay out of the way while it flows, speak up once it
  // stalls.
  if (input.msSinceLastEvent >= STALL_MS) {
    return { show: true, label: WRITING_LABEL, elapsed };
  }
  return HIDDEN;
}

export function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  if (total < 60) return `${total}s`;
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}m ${String(s).padStart(2, "0")}s`;
}
