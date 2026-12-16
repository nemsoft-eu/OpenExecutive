import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

// History says "Set aside" by matching the reason memory/facts.py writes, so
// the two strings must stay the same.
test("the set-aside reason matches memory/facts.py", () => {
  const py = readFileSync(new URL("../../core/openexecutive/memory/facts.py", import.meta.url), "utf8");
  const ts = readFileSync(new URL("../src/components/memories/CorrectionsTab.tsx", import.meta.url), "utf8");
  const fromPy = py.match(/^_SET_ASIDE_REASON = "([^"]+)"/m)?.[1];
  const fromTs = ts.match(/^const SET_ASIDE_REASON = "([^"]+)"/m)?.[1];
  assert.ok(fromPy, "facts.py has _SET_ASIDE_REASON");
  assert.equal(fromTs, fromPy);
});
