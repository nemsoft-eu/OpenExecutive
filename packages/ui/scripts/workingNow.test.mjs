import assert from "node:assert/strict";
import test from "node:test";
import { finishedBetween, stillWorking, workingLine } from "../src/lib/workingNowLines.ts";

const chat = (session_id, state, extra = {}) => ({ session_id, title: session_id, state, ...extra });

test("a chat that was working and is now done or waiting on you is news", () => {
  const before = [chat("a", "working"), chat("b", "waiting"), chat("c", "working"), chat("d", "done")];
  const after = [chat("a", "done"), chat("b", "needs_you"), chat("c", "working"), chat("d", "done")];
  assert.deepEqual(finishedBetween(before, after), [
    { sessionId: "a", title: "a", state: "done" },
    { sessionId: "b", title: "b", state: "needs_you" },
  ]);
});

test("a chat that left the list or was already done is not news", () => {
  assert.deepEqual(finishedBetween([chat("a", "working")], []), []);
  assert.deepEqual(finishedBetween([], [chat("a", "done")]), []);
});

test("each state has a plain line", () => {
  assert.equal(workingLine(chat("a", "working", { doing: "Searching your email" })), "Searching your email");
  assert.equal(workingLine(chat("a", "working")), "Working on it");
  assert.equal(workingLine(chat("a", "waiting")), "Starts when one of these finishes");
  assert.equal(workingLine(chat("a", "needs_you", { cards: 1 })), "Needs your OK");
  assert.equal(workingLine(chat("a", "needs_you", { cards: 3 })), "Needs your OK on 3 things");
  assert.equal(workingLine(chat("a", "done")), "Done · not opened yet");
});

test("Home's What I'm doing lists the chats still working or waiting their turn", () => {
  const chats = [chat("a", "working"), chat("b", "needs_you"), chat("c", "waiting"), chat("d", "done")];
  assert.deepEqual(stillWorking(chats).map((c) => c.session_id), ["a", "c"]);
  assert.deepEqual(stillWorking([]), []);
});
