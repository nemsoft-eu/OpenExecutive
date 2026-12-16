// Working now's words and what counts as news, apart from the store so the
// tests can load them (lib/workingNow).

import type { WorkingChat } from "./api";

export type Finished = { sessionId: string; title: string; state: "done" | "needs_you" };

/** What finished between two reads: a chat that was working or waiting and
 *  is now done or waiting on the person. A chat that left the list (opened,
 *  read) is not news. */
export function finishedBetween(before: WorkingChat[], after: WorkingChat[]): Finished[] {
  const was = new Map(before.map((c) => [c.session_id, c.state]));
  const out: Finished[] = [];
  for (const c of after) {
    const prev = was.get(c.session_id);
    if ((prev === "working" || prev === "waiting") && (c.state === "done" || c.state === "needs_you")) {
      out.push({ sessionId: c.session_id, title: c.title, state: c.state });
    }
  }
  return out;
}

/** The line under a chat's name on Working now, in plain words. */
export function workingLine(chat: WorkingChat): string {
  switch (chat.state) {
    case "working":
      return chat.doing || "Working on it";
    case "waiting":
      return "Starts when one of these finishes";
    case "needs_you":
      return chat.cards && chat.cards > 1 ? `Needs your OK on ${chat.cards} things` : "Needs your OK";
    default:
      return "Done · not opened yet";
  }
}

/** The chats Home's What I'm doing lists: the ones still working or waiting
 *  their turn. One that needs the person is For you's (its card is there),
 *  and a done one is the menu's to point at. */
export function stillWorking(chats: WorkingChat[]): WorkingChat[] {
  return chats.filter((c) => c.state === "working" || c.state === "waiting");
}
