"use client";

// Working now: the person's chats that are working, waiting their turn,
// waiting on them, or done and not opened yet. On Chats as a section, in the
// side menu as a short list, and a notice when one finishes while the person
// is somewhere else (lib/workingNow).

import { useEffect, useState } from "react";
import Link from "next/link";
import { createPortal } from "react-dom";
import { chatHref } from "@/lib/approvals";
import type { WorkingChat } from "@/lib/api";
import { onWorkingFinished, stillWorking, useWorkingNow, workingLine, type Finished } from "@/lib/workingNow";

function StateMark({ state }: { state: WorkingChat["state"] }) {
  if (state === "working") {
    return (
      <svg aria-hidden width="18" height="18" viewBox="0 0 18 18" className="flex-shrink-0 animate-spin motion-reduce:animate-none">
        <circle cx="9" cy="9" r="7" fill="none" className="stroke-accent/20" strokeWidth="2.4" />
        <path d="M9 2a7 7 0 0 1 7 7" fill="none" className="stroke-accent" strokeWidth="2.4" strokeLinecap="round" />
      </svg>
    );
  }
  if (state === "waiting") {
    return (
      <svg aria-hidden width="18" height="18" viewBox="0 0 18 18" className="flex-shrink-0">
        <circle cx="9" cy="9" r="7" fill="none" className="stroke-fg-subtle" strokeWidth="2" strokeDasharray="3 3" />
      </svg>
    );
  }
  if (state === "needs_you") {
    return (
      <svg aria-hidden width="18" height="18" viewBox="0 0 18 18" className="flex-shrink-0">
        <circle cx="9" cy="9" r="7" className="fill-amber-500/15 stroke-amber-600" strokeWidth="2" />
        <path d="M9 5.5v4M9 12v.5" className="stroke-amber-600" strokeWidth="2" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg aria-hidden width="18" height="18" viewBox="0 0 18 18" className="flex-shrink-0">
      <circle cx="9" cy="9" r="7" className="fill-emerald-500/15 stroke-emerald-600" strokeWidth="2" />
      <path d="M5.8 9.2l2.2 2.2 4-4.4" fill="none" className="stroke-emerald-600" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const LINE_TONE: Record<WorkingChat["state"], string> = {
  working: "text-fg-muted",
  waiting: "text-fg-subtle",
  needs_you: "text-amber-700 dark:text-amber-300",
  done: "text-emerald-700 dark:text-emerald-300",
};

function Row({
  chat,
  compact,
  active,
  onOpen,
}: {
  chat: WorkingChat;
  compact?: boolean;
  active?: boolean;
  onOpen?: (sessionId: string) => void;
}) {
  const body = (
    <>
      <span className="mt-0.5">
        <StateMark state={chat.state} />
      </span>
      <span className="min-w-0 flex-1">
        <span className={`block truncate text-fg ${chat.state === "done" ? "font-semibold" : "font-medium"} ${compact ? "text-sm" : "text-[15px]"}`}>
          {chat.title}
        </span>
        <span className={`block truncate text-xs ${LINE_TONE[chat.state]}`}>{workingLine(chat)}</span>
      </span>
    </>
  );
  const cls = `flex w-full items-start gap-2.5 rounded-lg text-left transition-colors hover:bg-surface-overlay ${
    compact ? "px-2 py-1.5" : "px-3 py-2.5"
  } ${active ? "bg-surface-overlay" : ""}`;
  // Waiting has no chat to open yet.
  if (chat.state === "waiting") return <div className={cls}>{body}</div>;
  if (onOpen) {
    return (
      <button type="button" onClick={() => onOpen(chat.session_id)} className={`${cls} cursor-pointer`}>
        {body}
      </button>
    );
  }
  return (
    <Link href={chatHref(chat.session_id) as string} className={cls}>
      {body}
    </Link>
  );
}

/** Working now on Chats: every chat of the person's on the list. */
export default function WorkingNowSection({ onOpen }: { onOpen?: (sessionId: string) => void }) {
  const { chats } = useWorkingNow();
  if (chats.length === 0) return null;
  return (
    <section aria-labelledby="working-now" className="mb-6">
      <h2 id="working-now" className="mb-2 px-1 text-sm font-semibold text-fg-muted">
        Working now <span className="font-normal text-fg-subtle">{chats.length}</span>
      </h2>
      <div className="rounded-2xl border border-line bg-surface-elevated p-1.5">
        {chats.map((c) => (
          <Row key={c.session_id} chat={c} onOpen={onOpen} />
        ))}
      </div>
    </section>
  );
}

/** Working now inside Home's What I'm doing: the chats still working or
 *  waiting their turn, the same rows as the side menu. */
export function WorkingNowHome({ chats, onOpen }: { chats: WorkingChat[]; onOpen?: (sessionId: string) => void }) {
  const shown = stillWorking(chats);
  if (shown.length === 0) return null;
  return (
    <div className="mt-4 first:mt-0">
      <h3 className="mb-2 text-sm font-medium text-fg-muted">Working on now</h3>
      <div className="rounded-2xl border border-line bg-surface-elevated p-1.5">
        {shown.map((c) => (
          <Row key={c.session_id} chat={c} onOpen={onOpen} />
        ))}
      </div>
    </div>
  );
}

// How many the side menu lists; the rest are on Chats.
const SIDEBAR_MAX = 4;

/** Working now in the side menu: the first few, with a link to the rest. */
export function WorkingNowSidebar({
  activeSessionId,
  onOpen,
}: {
  activeSessionId?: string;
  onOpen?: (sessionId: string) => void;
}) {
  const { chats } = useWorkingNow();
  if (chats.length === 0) return null;
  const more = chats.length - SIDEBAR_MAX;
  return (
    <section aria-labelledby="working-now-menu" className="px-3 pb-2">
      <h2 id="working-now-menu" className="flex justify-between px-2 pb-1 text-xs font-semibold text-fg-muted">
        <span>Working now</span>
        <span className="font-normal text-fg-subtle">{chats.length}</span>
      </h2>
      {chats.slice(0, SIDEBAR_MAX).map((c) => (
        <Row key={c.session_id} chat={c} compact active={c.session_id === activeSessionId} onOpen={onOpen} />
      ))}
      {more > 0 && (
        <Link href="/chats" className="block px-2 py-1 text-xs font-medium text-accent hover:underline">
          {more} more on Chats
        </Link>
      )}
    </section>
  );
}

// How long the notice stays when nobody touches it.
const NOTICE_MS = 12_000;

/** A short notice when a chat that was working finishes while the person
 *  is somewhere else: its name and Open. Not for the chat they have open. */
export function WorkingNowNotice({
  activeSessionId,
  onOpen,
}: {
  activeSessionId?: string;
  onOpen?: (sessionId: string) => void;
}) {
  const [shown, setShown] = useState<Finished | null>(null);
  useEffect(
    () =>
      onWorkingFinished((f) => {
        if (f.sessionId === activeSessionId) return;
        setShown(f);
      }),
    [activeSessionId],
  );
  useEffect(() => {
    if (!shown) return;
    const t = setTimeout(() => setShown(null), NOTICE_MS);
    return () => clearTimeout(t);
  }, [shown]);
  if (!shown || typeof document === "undefined") return null;
  const what = shown.state === "needs_you" ? "needs your OK" : "is done";
  // On the page itself: the side menu moves with a transform, and a fixed
  // box inside a transformed one would sit and clip inside the menu.
  return createPortal(
    <div
      role="status"
      className="fixed right-4 top-12 z-50 flex max-w-sm items-center gap-3 rounded-xl bg-zinc-900 px-4 py-2.5 text-sm text-zinc-50 shadow-lg dark:bg-zinc-100 dark:text-zinc-900"
    >
      <span className="min-w-0 truncate">
        {shown.title} {what}
      </span>
      {onOpen ? (
        <button
          type="button"
          onClick={() => {
            onOpen(shown.sessionId);
            setShown(null);
          }}
          className="flex-shrink-0 font-semibold text-indigo-300 hover:underline dark:text-indigo-700 cursor-pointer"
        >
          Open
        </button>
      ) : (
        <Link
          href={chatHref(shown.sessionId) as string}
          onClick={() => setShown(null)}
          className="flex-shrink-0 font-semibold text-indigo-300 hover:underline dark:text-indigo-700"
        >
          Open
        </Link>
      )}
      <button
        type="button"
        aria-label="Dismiss"
        onClick={() => setShown(null)}
        className="-mr-1 flex-shrink-0 rounded px-1 text-zinc-400 hover:text-zinc-100 dark:hover:text-zinc-900 cursor-pointer"
      >
        ×
      </button>
    </div>,
    document.body,
  );
}
