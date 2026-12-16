// Settings → Notifications: the signed-in person's own quiet hours, digest or
// instant, and whether urgent things get through (GET/PUT
// /notifications/settings). Types and wording only, kept free of React so
// scripts/ can test it.

export type QuietDays = "every_day" | "weekdays";
export type Delivery = "instant" | "digest";
export type RightNowPings = "off" | "important" | "everything";
/** How often their summaries come (reminders and alerts are not summaries). */
export type Summaries = "daily" | "weekly";

export interface QuietHours {
  enabled: boolean;
  /** HH:MM, 24-hour, in `effective_timezone`. May be later than `end`. */
  start: string;
  end: string;
  days: QuietDays;
}

export interface NotificationSettings {
  quiet_hours: QuietHours;
  delivery: Delivery;
  urgent_through: boolean;
  /** A chat message when Right now changes (the owner's). Absent on an
   * older backend. */
  right_now?: RightNowPings;
  /** A teammate's own morning brief (the owner's always comes). Absent on
   * an older backend. */
  morning_brief?: boolean;
  /** Daily or weekly summaries. Absent on an older backend. */
  summaries?: Summaries;
  /** The zone they chose; "" for the workspace's. */
  timezone: string;
  effective_timezone: string;
  /** Messages waiting for quiet hours to end or for their next brief. */
  held_count: number;
  /** They get the morning and end-of-day briefs (the account owner). */
  gets_briefs: boolean;
  updated_at: string;
}

export interface NotificationSettingsUpdate {
  quiet_hours: QuietHours;
  delivery: Delivery;
  urgent_through: boolean;
  right_now?: RightNowPings;
  morning_brief?: boolean;
  summaries?: Summaries;
  timezone: string;
}

export const DAYS_LABEL: Record<QuietDays, string> = {
  every_day: "Every day",
  weekdays: "Weekdays (weekends quiet all day)",
};

/** "10:00 pm" for "22:00". */
export function clockLabel(hhmm: string): string {
  const [h, m] = hhmm.split(":").map(Number);
  if (!Number.isFinite(h) || !Number.isFinite(m)) return hhmm;
  const suffix = h < 12 ? "am" : "pm";
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${suffix}`;
}

/** Whether the quiet hours run past midnight (22:00 → 07:00). */
export function crossesMidnight(q: Pick<QuietHours, "start" | "end">): boolean {
  return q.end <= q.start;
}

/** One line saying what the quiet hours do, from the person's side. */
export function quietSummary(q: QuietHours): string {
  if (!q.enabled) return "Off. Messages can reach you at any hour.";
  const span = `${clockLabel(q.start)} to ${clockLabel(q.end)}${crossesMidnight(q) ? " the next morning" : ""}`;
  return q.days === "weekdays"
    ? `Quiet from ${span} on weekdays, and all weekend.`
    : `Quiet from ${span}, every day.`;
}

/** Why the form can't be saved yet, or null. */
export function quietError(q: QuietHours): string | null {
  if (!q.enabled) return null;
  if (!/^\d{2}:\d{2}$/.test(q.start) || !/^\d{2}:\d{2}$/.test(q.end)) return "Pick a start and end time.";
  if (q.start === q.end) return "Quiet hours need to start and end at different times.";
  return null;
}

/** What "In my briefs" means for this person: the owner gets briefs; anyone
 * else gets the held messages on their own when the briefs go out. */
export function digestDescription(getsBriefs: boolean, summaries: Summaries = "daily"): string {
  if (getsBriefs && summaries === "weekly") {
    return "Held and added to your Monday week-ahead brief or Friday wrap-up, under “While you were away”.";
  }
  return getsBriefs
    ? "Held and added to your next morning brief or end-of-day digest, under “While you were away”."
    : "Held and sent to you together, in one message, when the morning and end-of-day briefs go out.";
}

export const SUMMARIES_LABEL: Record<Summaries, string> = {
  daily: "Daily",
  weekly: "Weekly",
};

/** What each choice sends, from the person's side: the owner gets the
 * briefs, a teammate their own morning brief. */
export function summariesDescription(choice: Summaries, getsBriefs: boolean): string {
  if (getsBriefs) {
    return choice === "weekly"
      ? "A week-ahead brief on Monday morning and a wrap-up of the week on Friday. No daily summaries."
      : "A morning brief every day, and an end-of-day digest when there's news.";
  }
  return choice === "weekly"
    ? "Your morning brief on Mondays only, covering what's new since last week."
    : "Your morning brief every morning there's something new.";
}

/** What they will get, one row per summary: [name, when]. */
export function summariesSchedule(choice: Summaries, getsBriefs: boolean): [string, string][] {
  if (!getsBriefs) {
    return choice === "weekly" ? [["Morning brief", "Mondays"]] : [["Morning brief", "Every day"]];
  }
  return choice === "weekly"
    ? [
        ["Week-ahead brief", "Mondays, morning"],
        ["Week wrap-up", "Fridays, afternoon"],
        ["Morning brief and end-of-day digest", "Off"],
      ]
    : [
        ["Morning brief", "Every day, morning"],
        ["End-of-day digest", "Every day, evening, when there's news"],
      ];
}

export const SUMMARIES_REALTIME =
  "Reminders, follow-ups and important nudges still come as they happen. If a big meeting is coming up midweek, you'll hear about it before it.";

/** What a teammate's morning brief switch does, from their side. */
export function morningBriefDescription(on: boolean): string {
  return on
    ? "On: each morning, a short message with what's new for you: cards waiting on you, your goals, what the Executive did for you. Nothing comes on a day with nothing new."
    : "Off: no morning brief. Home still shows what needs you.";
}

/** "2 messages are waiting for you", or null when none are. */
export function heldLine(count: number, delivery: Delivery): string | null {
  if (count <= 0) return null;
  const what = count === 1 ? "1 message is" : `${count} messages are`;
  return delivery === "digest"
    ? `${what} waiting for your next brief.`
    : `${what} waiting for your quiet hours to end.`;
}

/** The PUT body for a form state; the browser's zone fills an unset one, so
 * the times mean what the person sees. */
export function toUpdate(
  s: Pick<
    NotificationSettings,
    "quiet_hours" | "delivery" | "urgent_through" | "right_now" | "morning_brief" | "summaries" | "timezone"
  >,
  browserZone: string | null,
): NotificationSettingsUpdate {
  return {
    quiet_hours: { ...s.quiet_hours },
    delivery: s.delivery,
    urgent_through: s.urgent_through,
    ...(s.right_now ? { right_now: s.right_now } : {}),
    ...(typeof s.morning_brief === "boolean" ? { morning_brief: s.morning_brief } : {}),
    ...(s.summaries ? { summaries: s.summaries } : {}),
    timezone: s.timezone || browserZone || "",
  };
}

export const RIGHT_NOW_LABEL: Record<RightNowPings, string> = {
  off: "Off",
  important: "Important only",
  everything: "Everything",
};

/** What each Right now choice sends, from the person's side. */
export function rightNowDescription(choice: RightNowPings): string {
  if (choice === "off") return "Nothing. Home still updates through the day.";
  if (choice === "everything") return "A short message whenever something new shows on Home, up to 4 a day.";
  return "A short message when something new needs you: someone wrote to you, something is stuck or overdue, or a decision came up. Up to 4 a day.";
}

export const DELIVERY_LABEL: Record<Delivery, string> = {
  instant: "As they happen",
  digest: "In my briefs",
};

/** The Settings hub tile's one-line status. */
export function tileStatus(s: Pick<NotificationSettings, "quiet_hours" | "delivery">): string {
  const q = s.quiet_hours;
  const quiet = q.enabled ? `Quiet ${clockLabel(q.start)}–${clockLabel(q.end)}` : "Quiet hours off";
  return `${quiet} · ${DELIVERY_LABEL[s.delivery]}`;
}
