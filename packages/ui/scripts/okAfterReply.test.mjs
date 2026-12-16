import assert from "node:assert/strict";
import { test } from "node:test";

import { claimOk, dropAllOks, dropOk, hasOk, keepOk, onOkFree, releaseOk, takeOk } from "../src/lib/okAfterReply.ts";

test("a yes pressed while the reply runs is kept until the reply ends", () => {
  keepOk(7);
  assert.equal(hasOk(7), true);
  assert.deepEqual(takeOk(7), {});
  // Taken once: the second copy of the card has nothing to send.
  assert.equal(takeOk(7), null);
  assert.equal(hasOk(7), false);
});

test("an edited yes keeps what was changed", () => {
  keepOk(8, { input: { title: "Tax bills" } });
  assert.deepEqual(takeOk(8), { input: { title: "Tax bills" } });
});

test("Skip drops a kept yes", () => {
  keepOk(9);
  dropOk(9);
  assert.equal(takeOk(9), null);
});

test("closing the chat drops every kept yes", () => {
  keepOk(10);
  keepOk(11);
  dropAllOks();
  assert.equal(hasOk(10), false);
  assert.equal(takeOk(11), null);
});

test("only the chat's own copies of a card take or send a kept yes", async () => {
  const { readFile } = await import("node:fs/promises");
  const read = (path) => readFile(new URL(`../src/${path}`, import.meta.url), "utf8");
  const card = await read("components/ChatHeldActionCard.tsx");
  // Home shows the same card with neither lockApprove nor onApprove: it
  // never starts out kept and never sends one.
  // Under a running turn only where the finished reply's copy can send it
  // (not a shared chat's member): there the yes still waits for the reply.
  assert.match(card, /const inChat = \(lockApprove && keepYes\) \|\| onApprove !== undefined;/);
  assert.match(card, /disabled=\{busy !== null \|\| kept \|\| \(mustWait && !inChat\)\}/);
  assert.match(card, /useState\(\(\) => inChat && hasOk\(id\)\)/);
  assert.match(card, /const sendKept = kept && onApprove !== undefined && /);
  // The chat drops them when it closes.
  // The next-time box waits for the reply too: its pick would be lost when
  // the copy under the finished reply sends the kept yes.
  assert.match(card, /useNextTimeRule\([^;]*, editing \|\| mustWait\)/);
  const chat = await read("components/Chat.tsx");
  assert.match(chat, /useEffect\(\(\) => dropAllOks, \[\]\)/);
  // A failed reply drops them: no card comes back under it to send one.
  assert.match(chat, /dropAllOks\(\);\s+setMessages\(\(prev\) => \[\s+\.\.\.prev,\s+\{ role: "assistant", content: `Something went wrong/);
  // Switching to another chat (Chat isn't remounted) drops them too.
  assert.match(chat, /adoptedSessionIdRef\.current = initialSessionId;\s+\/\/[^\n]*\n\s+dropAllOks\(\);/);
});

test("two kept yeses go one turn at a time", () => {
  dropAllOks();
  keepOk(20);
  keepOk(21);
  let freed = 0;
  const stop = onOkFree(() => freed++);
  // The first goes; the second waits for its turn to end, still kept.
  assert.deepEqual(claimOk(20), {});
  assert.equal(claimOk(21), "wait");
  assert.equal(hasOk(21), true);
  // Its turn ended: the next may go.
  releaseOk(20);
  assert.equal(freed, 1);
  assert.deepEqual(claimOk(21), {});
  releaseOk(21);
  stop();
  // Nothing kept: nothing to claim.
  assert.equal(claimOk(22), null);
});
