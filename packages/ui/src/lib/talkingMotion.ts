// How the Council mark moves while the Executive talks: the seats ripple out
// round the ring and the Executive in the middle beats. Pure, so it is tested
// without a browser; components/BrandMark.tsx draws it.

/** How far out a seat moves (0..1) while the Executive talks: a wave that
 *  travels round the ring. `talk` is how loud it is, `t` seconds. */
export function seatPush(talk: number, t: number, seat: number): number {
  return Math.max(0, talk) * (0.55 + 0.45 * Math.sin(t * 9 - seat * 0.9));
}

/** The middle dot's size while the Executive talks (1 = still). */
export function centerScale(talk: number, t: number): number {
  return 1 + Math.max(0, talk) * 0.17 * (0.6 + 0.4 * Math.sin(t * 7));
}

/** How loud the Executive "talks" while it works on a reply: the working
 *  mark plays the talking motion at this steady level. */
export const WORKING_LEVEL = 0.8;

export interface TalkingMark {
  /** The ring's opacity: it fades back as the seats move out. */
  ring: number;
  /** Each seat's middle and radius, in the mark's 48-unit box. */
  seats: { cx: number; cy: number; r: number }[];
  /** The Executive's radius in the middle. */
  core: number;
}

/** The Council mark while the Executive talks, in its 48-unit box. `level`
 *  is how loud (0..1), `t` seconds. At level 0 it is the still mark. */
export function talkingMark(level: number, t: number): TalkingMark {
  const lv = Math.min(1, Math.max(0, level));
  const seats = [];
  for (let i = 0; i < 9; i++) {
    const a = (i * 40 * Math.PI) / 180;
    const push = seatPush(lv, t, i);
    const r = 14 + push * 3.3;
    seats.push({ cx: 24 + r * Math.sin(a), cy: 24 - r * Math.cos(a), r: 2.9 * (1 + push * 0.26) });
  }
  return { ring: 0.75 - lv * 0.5, seats, core: 6 * centerScale(lv, t) };
}
