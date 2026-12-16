import assert from "node:assert/strict";
import test from "node:test";
import {
  LABEL_WAIT_AFTER_MS,
  SHOW_ELAPSED_AFTER_MS,
  STALL_MS,
  formatElapsed,
  plainLabel,
  turnStatus,
} from "../src/lib/turnStatus.ts";

const base = {
  isLoading: true,
  hasText: false,
  isConsulting: false,
  activityLabel: null,
  inCommittee: false,
  msSinceTurnStart: 0,
  msSinceLastEvent: 0,
  fallbackLabel: "Thinking it through",
};

test("nothing shows when no turn is running", () => {
  assert.deepEqual(turnStatus({ ...base, isLoading: false, isConsulting: true }), {
    show: false,
    label: null,
    elapsed: null,
  });
});

test("before any event it reads the message, then thinks it through", () => {
  assert.deepEqual(turnStatus(base), { show: true, label: "Reading your message", elapsed: null });
  const later = turnStatus({ ...base, msSinceTurnStart: LABEL_WAIT_AFTER_MS });
  assert.equal(later.label, "Thinking it through");
});

test("a tool round shows its activity label", () => {
  const s = turnStatus({ ...base, isConsulting: true, activityLabel: "Consulting specialists…" });
  assert.equal(s.show, true);
  assert.equal(s.label, "Consulting specialists");
});

test("a tool round after text has streamed still shows", () => {
  const s = turnStatus({
    ...base,
    hasText: true,
    isConsulting: true,
    activityLabel: "Searching the web…",
  });
  assert.equal(s.show, true);
  assert.equal(s.label, "Searching the web");
});

test("a tool round with no label, or the old bare one, says it is thinking it through", () => {
  assert.equal(turnStatus({ ...base, isConsulting: true }).label, "Thinking it through");
  assert.equal(turnStatus({ ...base, isConsulting: true, activityLabel: "Working…" }).label, "Thinking it through");
});

test("labels show plain: no trailing ellipsis, one line", () => {
  assert.equal(plainLabel("Checking your calendar…"), "Checking your calendar");
  assert.equal(plainLabel("  Reading\n your   email... "), "Reading your email");
  assert.equal(plainLabel(""), "Thinking it through");
  assert.equal(plainLabel(null, "Fallback"), "Fallback");
  assert.equal(plainLabel("Working on it"), "Thinking it through");
});

test("a label the server cut short loses its ellipsis: the line's dots follow it", () => {
  const cut = "Updating the record in Salesforce for Acme Corporation Holdi…";
  assert.equal(plainLabel(cut), cut.slice(0, -1));
  assert.equal(plainLabel("Using a connected tool…"), "Using a connected tool");
});

test("flowing text hides the status; stalled text brings it back", () => {
  const flowing = turnStatus({ ...base, hasText: true, msSinceLastEvent: STALL_MS - 1 });
  assert.equal(flowing.show, false);
  const stalled = turnStatus({ ...base, hasText: true, msSinceLastEvent: STALL_MS });
  assert.deepEqual(stalled, { show: true, label: "Writing the answer", elapsed: null });
});

test("committee review says each phase in plain words, even after text", () => {
  const at = (committeePhase) =>
    turnStatus({ ...base, hasText: true, inCommittee: true, committeePhase, isConsulting: true });
  assert.equal(at("drafting").show, true);
  assert.equal(at("drafting").label, "Drafting the answer");
  assert.equal(at("reviewing").label, "Checking it over");
  assert.equal(at("finalizing").label, "Making changes");
  assert.equal(at(null).label, "Thinking it through");
});

test("elapsed time appears only once the turn has run a while", () => {
  assert.equal(
    turnStatus({ ...base, msSinceTurnStart: SHOW_ELAPSED_AFTER_MS - 1 }).elapsed,
    null,
  );
  assert.equal(turnStatus({ ...base, msSinceTurnStart: 42_300 }).elapsed, "42s");
  assert.equal(turnStatus({ ...base, msSinceTurnStart: 72_300 }).elapsed, "1m 12s");
});

test("formatElapsed", () => {
  assert.equal(formatElapsed(0), "0s");
  assert.equal(formatElapsed(-5), "0s");
  assert.equal(formatElapsed(59_999), "59s");
  assert.equal(formatElapsed(60_000), "1m 00s");
  assert.equal(formatElapsed(65_000), "1m 05s");
  assert.equal(formatElapsed(3_725_000), "62m 05s");
});
