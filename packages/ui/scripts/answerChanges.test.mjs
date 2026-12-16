import assert from "node:assert/strict";
import test from "node:test";
import { changesMarkdown } from "../src/lib/answerChanges.ts";

test("a wrong date or amount is crossed out next to the right one", () => {
  assert.equal(
    changesMarkdown(
      "Delivery is set for the 14th. The total is $13,800 with the discount.",
      "Delivery is set for the 18th. The total is $14,200 with the discount.",
    ),
    "Delivery is set for the ~~14th~~ 18th. The total is ~~$13,800~~ $14,200 with the discount.",
  );
});

test("a wrong time or day is crossed out", () => {
  assert.equal(
    changesMarkdown("It starts at 3 pm on Tuesday.", "It starts at 1 pm on Wednesday."),
    "It starts at ~~3~~ 1 pm on ~~Tuesday~~ Wednesday.",
  );
});

test("rewording, case and punctuation show nothing", () => {
  assert.equal(
    changesMarkdown(
      "Yes, both checks are still running, and each runs every 3 hours at 3:00 pm,",
      "Yes. Both checks are still set up, and each runs every 3 hours at 3:00 pm.",
    ),
    "Yes. Both checks are still set up, and each runs every 3 hours at 3:00 pm.",
  );
});

test("an unchanged answer comes back as it is", () => {
  assert.equal(changesMarkdown("Same words here.\n", "Same words here.\n"), "Same words here.\n");
});

test("a long rewrite with dates in it is not marked", () => {
  const before =
    "It covers Tuesday, Dec 8 through Saturday, Dec 12, and runs in my own browser. Nothing has been booked yet.";
  const after = "It checks all day, using my own browser signed in to your MyDisney account.";
  assert.equal(changesMarkdown(before, after), after);
});

test("a sentence taken out or added shows nothing", () => {
  assert.equal(
    changesMarkdown("Runs until Sunday. Each run emails you on Dec 6.", "Runs until Sunday."),
    "Runs until Sunday.",
  );
  assert.equal(
    changesMarkdown("Runs until Sunday.", "Runs until Sunday. It covers Dec 6 too."),
    "Runs until Sunday. It covers Dec 6 too.",
  );
});

test("a fact inside bold is crossed out outside the bold marks", () => {
  assert.equal(
    changesMarkdown("The total is **$13,800** today.", "The total is **$14,200** today."),
    "The total is ~~$13,800~~ **$14,200** today.",
  );
});

test("a list renumbered is not a fact", () => {
  assert.equal(changesMarkdown("1. Call Pat\n2. Email Sam", "1. Email Sam\n2. Call Pat"), "1. Email Sam\n2. Call Pat");
});

test("nothing is crossed out in code or links", () => {
  assert.equal(
    changesMarkdown("Run `job 14` now, see [page 3](https://x).", "Run `job 18` now, see [page 4](https://x)."),
    "Run `job 18` now, see [page 4](https://x).",
  );
});

test("a very long answer comes back as it is", () => {
  const long = "word ".repeat(20_000);
  assert.equal(changesMarkdown(long, `${long}more`), `${long}more`);
});

test("a web or email address is never crossed out", () => {
  assert.equal(
    changesMarkdown("Track it at https://x.example/o/1413 today.", "Track it at https://x.example/o/1418 today."),
    "Track it at https://x.example/o/1418 today.",
  );
  assert.equal(changesMarkdown("Mail ops1@x.example now.", "Mail ops2@x.example now."), "Mail ops2@x.example now.");
});

test("everyday words that look like dates are not facts", () => {
  assert.equal(changesMarkdown("She sat down with us.", "She left on Monday with us."), "She left on Monday with us.");
  assert.equal(changesMarkdown("It ends May 6.", "It ends May 9."), "It ends May ~~6~~ 9.");
});

test("an approximate amount is crossed out too", () => {
  assert.equal(changesMarkdown("Costs ~$13,800 now.", "Costs ~$14,200 now."), "Costs ~~$13,800~~ ~$14,200 now.");
});

test("nothing is crossed out in a code block inside a list item or indented", () => {
  const listed = "1. Run:\n   ```\n   job 18\n   ```\n";
  assert.equal(changesMarkdown("1. Run:\n   ```\n   job 14\n   ```\n", listed), listed);
  assert.equal(changesMarkdown("Run:\n\n    job 14 now\n", "Run:\n\n    job 18 now\n"), "Run:\n\n    job 18 now\n");
});

test("nothing is crossed out in a link with a title", () => {
  const after = '[the 4 pm slot](https://x "Book it")';
  assert.equal(changesMarkdown('[the 3 pm slot](https://x "Book it")', after), after);
});

test("a sign changed is a fact", () => {
  assert.equal(changesMarkdown("The balance is -$200 now.", "The balance is $200 now."), "The balance is ~~-$200~~ $200 now.");
  assert.equal(changesMarkdown("Growth was -5% this year.", "Growth was +5% this year."), "Growth was ~~-5%~~ +5% this year.");
});

test("the same fact written another way is not crossed out", () => {
  assert.equal(changesMarkdown("Meet at 3PM on Dec 14.", "Meet at 3pm on December 14."), "Meet at 3pm on December 14.");
  assert.equal(changesMarkdown("Revenue was $5K last Q3.", "Revenue was $5k last q3."), "Revenue was $5k last q3.");
  assert.equal(changesMarkdown("Meet at 3PM today.", "Meet at 3 pm today."), "Meet at 3 pm today.");
});

test("an amount or date that only differs in its separators is still a change", () => {
  assert.equal(changesMarkdown("The deposit is $1,400 today.", "The deposit is $14.00 today."), "The deposit is ~~$1,400~~ $14.00 today.");
  assert.equal(changesMarkdown("It is due 12/1 now.", "It is due 1/21 now."), "It is due ~~12/1~~ 1/21 now.");
});

test("nothing is crossed out in a compact table row", () => {
  assert.equal(changesMarkdown("|Item|14|\n|---|---|", "|Item|18|\n|---|---|"), "|Item|18|\n|---|---|");
});

test("a thousands comma or :00 before pm is not a change", () => {
  assert.equal(changesMarkdown("Meet at 3:00pm.", "Meet at 3pm."), "Meet at 3pm.");
  assert.equal(changesMarkdown("Meet at 3:00 pm.", "Meet at 3 pm."), "Meet at 3 pm.");
  assert.equal(changesMarkdown("The fee is $1,000 total.", "The fee is $1000 total."), "The fee is $1000 total.");
});

test("a rewritten answer or a reworded clause is not marked", () => {
  const after = "We ship 20 boxes on the 2nd and invoice 12 days later.";
  assert.equal(changesMarkdown("Dana will pay $500 on the 14th and Sam sends 3 units.", after), after);
  assert.equal(
    changesMarkdown("The meeting is at 3pm with the whole team today.", "The meeting moved to 4pm with the whole team today."),
    "The meeting moved to 4pm with the whole team today.",
  );
});

test("a long code block is fast", () => {
  const block = "```\n" + "a\n".repeat(29_000) + "```";
  const started = Date.now();
  changesMarkdown(block, `${block}\nmore`);
  assert.ok(Date.now() - started < 500);
});

test("a short answer with one fact fixed is marked", () => {
  assert.equal(changesMarkdown("At 3pm.", "At 4pm."), "At ~~3pm~~ 4pm.");
});

test("no cents is the same amount", () => {
  assert.equal(changesMarkdown("The price is $5.00 each.", "The price is $5 each."), "The price is $5 each.");
});

test("a fact with a mark inside it is not crossed out", () => {
  assert.equal(changesMarkdown("Ship in 3~5 days.", "Ship in 4~6 days."), "Ship in 4~6 days.");
});
