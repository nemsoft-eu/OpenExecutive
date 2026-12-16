// Whether the person is away from the chat their running turn answers in
// (POST /chat/away): the page keeps the turn's stream when they move to
// another chat, so the server can't tell they left. A reply that finishes
// while they're away stays new on Chats; coming back before it finishes
// makes it read again.

export interface TurnPlace {
  /** The chat the turn answers in; undefined for a new chat before it has an id. */
  turnChat: string | undefined;
  /** Whether the server was last told the person is away. */
  away: boolean;
}

/** What to tell the server when the page shows chat `shown` (undefined: a
 * new, empty chat) while a turn runs: "away", "back", or nothing (null). */
export function onChatShown(place: TurnPlace, shown: string | undefined): "away" | "back" | null {
  const here = place.turnChat !== undefined && shown === place.turnChat;
  if (!place.away && !here) return "away";
  if (place.away && here) return "back";
  return null;
}
