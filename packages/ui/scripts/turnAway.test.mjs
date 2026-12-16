import assert from "node:assert/strict";
import test from "node:test";
import { onChatShown } from "../src/lib/turnAway.ts";

test("leaving the running chat says away once, coming back says back", () => {
  const place = { turnChat: "A", away: false };
  assert.equal(onChatShown(place, "A"), null); // the parent echoing the chat's own id
  assert.equal(onChatShown(place, "B"), "away");
  place.away = true;
  assert.equal(onChatShown(place, "C"), null); // still away
  // The old stream's chunks don't move where the turn answers: back to A is back.
  assert.equal(onChatShown(place, "A"), "back");
});

test("a new chat left before its id came is recognised once it has one", () => {
  const place = { turnChat: undefined, away: false };
  assert.equal(onChatShown(place, "B"), "away");
  place.away = true;
  place.turnChat = "A"; // the stream named the new chat after they left
  assert.equal(onChatShown(place, "A"), "back");
});

test("starting a new empty chat mid-answer is leaving", () => {
  assert.equal(onChatShown({ turnChat: "A", away: false }, undefined), "away");
});
