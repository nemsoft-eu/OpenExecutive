// A yes pressed on a chat card while the reply that held it is still being
// written. The OK goes through the chat as a turn of its own, so it can only
// go once that reply ends: until then it is kept here, by card id, and the
// card says it will go then. The card is shown again under the finished
// reply (a new copy of it), which takes the OK from here and sends it
// through the chat. Only a copy with the chat's Approve takes it.
//
// In memory only: the chat drops every kept OK when it closes (Chat's
// cleanup), and the card asks again.

export interface OkAfterReply {
  input?: Record<string, string>;
}

const kept = new Map<number, OkAfterReply>();
// The card whose kept yes is going now: its turn runs, and the chat takes
// one turn at a time, so any other kept yes waits for it.
let going: number | null = null;
const freed = new Set<() => void>();

export function keepOk(id: number, ok: OkAfterReply = {}): void {
  kept.set(id, ok);
}

export function hasOk(id: number): boolean {
  return kept.has(id);
}

// Hands the OK over once, so two copies of the card never both send it.
export function takeOk(id: number): OkAfterReply | null {
  const ok = kept.get(id);
  if (ok === undefined) return null;
  kept.delete(id);
  return ok;
}

export function dropOk(id: number): void {
  kept.delete(id);
}

// Takes a kept yes to send now, or "wait" while another one is going.
export function claimOk(id: number): OkAfterReply | null | "wait" {
  if (!kept.has(id)) return null;
  if (going !== null && going !== id) return "wait";
  going = id;
  return takeOk(id);
}

// That yes's turn ended: the next kept one may go.
export function releaseOk(id: number): void {
  if (going !== id) return;
  going = null;
  for (const fn of [...freed]) fn();
}

// Hear when no kept yes is going any more.
export function onOkFree(fn: () => void): () => void {
  freed.add(fn);
  return () => {
    freed.delete(fn);
  };
}

// The chat closed: nothing it kept goes on its own.
export function dropAllOks(): void {
  kept.clear();
  going = null;
}
