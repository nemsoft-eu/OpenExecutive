/** Which card a proposal is answered on: its own kind (a held step, an
 * In training card, a new sender's request), each with its own buttons, or
 * the plain card. Someone else's card shown to read (`lookOnly`) is always
 * the plain one, so no button there answers it for them. */
export type OwnCardKind = "roster" | "lead" | "held" | "plain";

export function ownCardKind(panel: string | null | undefined, hasRosterRequest: boolean, lookOnly: boolean): OwnCardKind {
  if (lookOnly) return "plain";
  if (panel === "new_sender" && hasRosterRequest) return "roster";
  if (panel === "lead") return "lead";
  if (panel === "held") return "held";
  return "plain";
}
