import assert from "node:assert/strict";
import test from "node:test";
import { aboutPage, mentions, nameWords } from "../src/lib/topicRelated.ts";

test("nameWords keeps the words that name a page", () => {
  assert.deepEqual(nameWords("Lakeview cabin, Christmas"), ["lakeview", "cabin", "christma"]);
  assert.deepEqual(nameWords("Brightline Studio (our company)"), ["brightline", "studio"]);
  assert.deepEqual(nameWords("Dana Lee"), ["dana", "lee"]);
  assert.deepEqual(nameWords("The 2027 plan"), ["2027"]);
  assert.deepEqual(nameWords("Our team"), []);
  assert.deepEqual(nameWords("This year's budget"), ["year", "budget"]);
});

test("mentions needs every word of a short name, two of a long one", () => {
  assert.ok(mentions("Dana Lee signs off on every order", nameWords("Dana Lee")));
  assert.ok(!mentions("Dana from accounting called", nameWords("Dana Lee")));
  const launch = nameWords("Spring product launch plan");
  assert.ok(mentions("Launch price is $29 for the spring product", launch));
  assert.ok(!mentions("Spring cleaning on Saturday", launch));
  assert.ok(!mentions("anything", []));
});

test("mentions reads plurals and possessives as the same word", () => {
  assert.ok(mentions("Riley's channel passed 1,240 followers", nameWords("Riley channels")));
  assert.ok(mentions("Dropped off at the Lees' house", nameWords("Lee house")));
});

test("a page whose name starts with a common word still finds its lines", () => {
  const budget = nameWords("This year's budget");
  assert.ok(mentions("The budget for next year is $40k", budget));
  assert.ok(!mentions("This one is about the office move", budget));
});

test("aboutPage picks the rows about the page", () => {
  const rows = [
    { t: "Lakeview cabin check-in is 4 PM" },
    { t: "The cabin at Lakeview is paid in full" },
    { t: "Lunch with Jordan" },
  ];
  assert.deepEqual(
    aboutPage(rows, "Lakeview cabin", (r) => r.t).map((r) => r.t),
    ["Lakeview cabin check-in is 4 PM", "The cabin at Lakeview is paid in full"],
  );
});
