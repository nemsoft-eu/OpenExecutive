import assert from "node:assert/strict";
import test from "node:test";
import { ownCardKind } from "../src/lib/ownCardKind.ts";

test("a card's own kind picks the card it is answered on", () => {
  assert.equal(ownCardKind("held", false, false), "held");
  assert.equal(ownCardKind("lead", false, false), "lead");
  assert.equal(ownCardKind("new_sender", true, false), "roster");
  assert.equal(ownCardKind("new_sender", false, false), "plain");
});

test("someone else's card shown to read is always the plain card, with no buttons of its own", () => {
  for (const panel of ["held", "lead", "new_sender"]) assert.equal(ownCardKind(panel, true, true), "plain");
});
