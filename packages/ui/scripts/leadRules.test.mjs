import assert from "node:assert/strict";
import test from "node:test";
import { describeRule, kindGoes, ruleAfterYes, rulesChangeLine, rulesSummary } from "../src/lib/leadRules.ts";

test("Your rules line: none yet, then what each kind does", () => {
  assert.match(rulesSummary([]), /^None yet\. Approvals decides everything\./);
  assert.match(rulesSummary([{ kind: "person", value: "Dana", effect: "wait" }]), /^A Waits rule always waits/);
});

test("a rule with no effect reads as Waits", () => {
  assert.equal(
    rulesChangeLine([{ kind: "domain", value: "example.com" }, { kind: "amount", value: "500", effect: "go" }]),
    "1 goes on its own, 1 always waits.",
  );
});

test("the line under Approvals shows only once there are rules", () => {
  assert.equal(rulesChangeLine([]), null);
  assert.equal(
    rulesChangeLine([
      { kind: "amount", value: "500", effect: "go" },
      { kind: "person", value: "Priya Nair", effect: "go" },
      { kind: "amount", value: "5000", effect: "wait" },
    ]),
    "2 go on their own, 1 always waits.",
  );
});

test("a rule reads by its effect", () => {
  assert.equal(describeRule({ kind: "amount", value: "500", effect: "go" }), "Amounts under 500");
  assert.equal(describeRule({ kind: "amount", value: "5000", effect: "wait" }), "Any amount of 5,000 or more");
  assert.equal(describeRule({ kind: "domain", value: "acme.example", effect: "go" }), "Anything only to people at acme.example");
});

test("an unknown kind shows its value", () => {
  assert.equal(describeRule({ kind: "other", value: "x" }), "x");
});

test("words can only wait; amount, person and company can go", () => {
  assert.equal(kindGoes("words"), false);
  for (const kind of ["amount", "person", "domain"]) assert.equal(kindGoes(kind), true);
});

test("a topic rule names the topic, and every topic can go or wait", async () => {
  const { TOPICS } = await import("../src/lib/leadRules.ts");
  assert.equal(describeRule({ kind: "topic", value: "share", effect: "go" }), "Anything about sharing");
  assert.equal(describeRule({ kind: "topic", value: "delete", effect: "wait" }), "Anything about deleting or cancelling");
  assert.equal(kindGoes("topic"), true);
  assert.deepEqual(
    TOPICS.map((t) => t.value),
    ["money", "contracts", "people_decisions", "delete", "share", "someone_new", "big_send"],
  );
});

test("a Next time choice adds its own offer, and only once the yes went", async () => {
  const offers = [{ kind: "topic", value: "money" }, { kind: "person", value: "Dana" }];
  // The second choice adds the second offer, ahead of the box's pick.
  assert.deepEqual(await ruleAfterYes(offers, true, 1, 0, () => true), offers[1]);
  assert.deepEqual(await ruleAfterYes(offers, true, undefined, 0, () => true), offers[0]);
  // The plain yes adds nothing.
  assert.equal(await ruleAfterYes(offers, true, undefined, -1, () => true), null);
  // Not carried out (an Approve through the chat came back waiting): nothing.
  assert.equal(await ruleAfterYes(offers, true, 1, -1, async () => false), null);
  // Not shown (changed, or not the owner): nothing.
  assert.equal(await ruleAfterYes(offers, false, 1, -1, () => true), null);
});
