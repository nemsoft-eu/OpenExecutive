// The Learning screen's lists, from what GET /memories/reflection
// already returns (memory/lessons, memory/replay). Pure, so
// scripts/learning.test.mjs runs it.

/** Live lessons whose chats so far went worse more often than fine. The
 * review retires one on its own once it has reached enough chats; these are
 * the ones heading that way. */
export function unhelpfulLessonIds(
  lessons: { id: number; retired_at: string | null; fine_after: number; miss_after: number }[],
): number[] {
  return lessons.filter((l) => l.retired_at === null && l.miss_after > l.fine_after).map((l) => l.id);
}

/** Every id in `ids` selected, or, when they all already are, none of them. */
export function toggleAll(selected: ReadonlySet<number>, ids: number[]): Set<number> {
  const next = new Set(selected);
  const all = ids.length > 0 && ids.every((id) => next.has(id));
  for (const id of ids) {
    if (all) next.delete(id);
    else next.add(id);
  }
  return next;
}

/**
 * A forget that waits for Undo. `hold` keeps the items for `delayMs`, then
 * sends each and tells `onSent` how many failed; a second `hold` sends the
 * first batch straight away; `undo` takes the batch back unsent; `flush`
 * sends it now (unmount, page close).
 */
export class DeferredForget<T> {
  private batch: {
    items: T[];
    onSent: (items: T[], failed: number) => void;
    timer: ReturnType<typeof setTimeout>;
  } | null = null;
  private readonly send: (item: T, keepalive: boolean) => Promise<unknown>;
  private readonly delayMs: number;
  constructor(send: (item: T, keepalive: boolean) => Promise<unknown>, delayMs: number) {
    this.send = send;
    this.delayMs = delayMs;
  }

  get waiting(): T[] {
    return this.batch ? [...this.batch.items] : [];
  }

  hold(items: T[], onSent: (items: T[], failed: number) => void = () => {}): void {
    void this.flush();
    if (items.length === 0) return;
    this.batch = { items, onSent, timer: setTimeout(() => void this.flush(), this.delayMs) };
  }

  /** The batch taken back, or [] when nothing was waiting. */
  undo(): T[] {
    const b = this.take();
    return b ? b.items : [];
  }

  async flush({ keepalive = false }: { keepalive?: boolean } = {}): Promise<void> {
    const b = this.take();
    if (!b) return;
    const results = await Promise.allSettled(b.items.map((item) => this.send(item, keepalive)));
    b.onSent(b.items, results.filter((r) => r.status === "rejected").length);
  }

  private take() {
    const b = this.batch;
    if (b) clearTimeout(b.timer);
    this.batch = null;
    return b;
  }
}
