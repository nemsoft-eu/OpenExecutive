import assert from "node:assert/strict";
import test from "node:test";
import { centerScale, seatPush, talkingMark, WORKING_LEVEL } from "../src/lib/talkingMotion.ts";

const near = (a, b, by = 1e-9) => assert.ok(Math.abs(a - b) < by, `${a} != ${b}`);

test("quiet, the talking mark is the still Council mark", () => {
  const m = talkingMark(0, 1.7);
  near(m.ring, 0.75);
  near(m.core, 6);
  // Where BrandMark's SEATS sit (two decimals there).
  near(m.seats[0].cx, 24);
  near(m.seats[0].cy, 10);
  near(m.seats[1].cx, 33, 0.01);
  near(m.seats[1].cy, 13.28, 0.01);
  for (const s of m.seats) near(s.r, 2.9);
});

test("talking, the seats ripple out round the ring and the middle beats", () => {
  const t = 0.4;
  const m = talkingMark(WORKING_LEVEL, t);
  near(m.ring, 0.75 - WORKING_LEVEL * 0.5);
  near(m.core, 6 * centerScale(WORKING_LEVEL, t));
  m.seats.forEach((s, i) => {
    const push = seatPush(WORKING_LEVEL, t, i);
    near(Math.hypot(s.cx - 24, s.cy - 24), 14 + push * 3.3);
    near(s.r, 2.9 * (1 + push * 0.26));
  });
  // The wave travels: neighbouring seats are at different points of it.
  assert.notEqual(m.seats[0].r, m.seats[1].r);
  // A level past 1 is held at 1.
  assert.deepEqual(talkingMark(3, t), talkingMark(1, t));
});
