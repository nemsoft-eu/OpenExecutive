"use client";

// Working now: the person's chats that are working, waiting their turn,
// waiting on them, or done and not opened yet (GET /sessions/working). One
// store for the whole page, read while anything shows it: often while
// something is working, rarely otherwise, and at once when something starts
// alongside (WORKING_CHANGED_EVENT) or a chat is opened (CHATS_READ_EVENT).
// When a chat that was working finishes, `onFinished` listeners hear it, so
// the page can say so wherever the person is.

import { useSyncExternalStore } from "react";
import { CHATS_READ_EVENT, getWorkingNow, WORKING_CHANGED_EVENT, type WorkingChat } from "@/lib/api";
import { finishedBetween, type Finished } from "@/lib/workingNowLines";

export { finishedBetween, stillWorking, workingLine, type Finished } from "@/lib/workingNowLines";

// How often to read again while something is working, and otherwise.
export const WORKING_POLL_MS = 6_000;
export const IDLE_POLL_MS = 45_000;


type Snapshot = { chats: WorkingChat[]; loaded: boolean };

const EMPTY: Snapshot = { chats: [], loaded: false };
let snapshot: Snapshot = EMPTY;
const listeners = new Set<() => void>();
const finishedListeners = new Set<(f: Finished) => void>();
let timer: ReturnType<typeof setTimeout> | null = null;
let inFlight = false;
let again = false;

function busy(chats: WorkingChat[]): boolean {
  return chats.some((c) => c.state === "working" || c.state === "waiting");
}

function schedule() {
  if (timer) clearTimeout(timer);
  timer = null;
  if (listeners.size === 0) return;
  timer = setTimeout(read, busy(snapshot.chats) ? WORKING_POLL_MS : IDLE_POLL_MS);
}

async function read() {
  if (typeof document !== "undefined" && document.hidden) {
    schedule();
    return;
  }
  if (inFlight) {
    again = true;
    return;
  }
  inFlight = true;
  try {
    const chats = await getWorkingNow();
    const before = snapshot.loaded ? snapshot.chats : [];
    snapshot = { chats, loaded: true };
    listeners.forEach((fn) => fn());
    for (const f of finishedBetween(before, chats)) finishedListeners.forEach((fn) => fn(f));
  } catch {
    // Keeps what it had; the next read tries again.
  } finally {
    inFlight = false;
    if (again) {
      again = false;
      void read();
    } else {
      schedule();
    }
  }
}

function onNudge() {
  void read();
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  if (listeners.size === 1) {
    window.addEventListener(WORKING_CHANGED_EVENT, onNudge);
    window.addEventListener(CHATS_READ_EVENT, onNudge);
    document.addEventListener("visibilitychange", onNudge);
    void read();
  }
  return () => {
    listeners.delete(fn);
    if (listeners.size === 0) {
      window.removeEventListener(WORKING_CHANGED_EVENT, onNudge);
      window.removeEventListener(CHATS_READ_EVENT, onNudge);
      document.removeEventListener("visibilitychange", onNudge);
      if (timer) clearTimeout(timer);
      timer = null;
    }
  };
}

/** The person's Working now list, kept fresh while the component shows. */
export function useWorkingNow(): Snapshot {
  return useSyncExternalStore(subscribe, () => snapshot, () => EMPTY);
}

/** Hear when a chat that was working finishes. */
export function onWorkingFinished(fn: (f: Finished) => void): () => void {
  finishedListeners.add(fn);
  return () => {
    finishedListeners.delete(fn);
  };
}

/** Read again now (after Start alongside). */
export function nudgeWorkingNow(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(WORKING_CHANGED_EVENT));
}
