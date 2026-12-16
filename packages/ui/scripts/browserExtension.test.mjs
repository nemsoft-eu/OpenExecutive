// The Open Executive browser extension's shared rules (packages/extension/shared.js
// and site-rules.js):
// which fields it never types into, which pages it never touches, and which
// site counts as a connected Open Executive.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const rules = readFileSync(new URL("../../extension/site-rules.js", import.meta.url), "utf8");
const src = readFileSync(new URL("../../extension/shared.js", import.meta.url), "utf8");
const sandbox = { URL };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(rules, sandbox);
vm.runInContext(src, sandbox);
const OE = sandbox.OE;

test("never types into passwords, card numbers and codes", () => {
  assert.equal(OE.sensitiveField({ type: "password" }), true);
  assert.equal(OE.sensitiveField({ type: "text", autocomplete: "cc-number" }), true);
  assert.equal(OE.sensitiveField({ type: "tel", name: "cardNumber" }), true);
  assert.equal(OE.sensitiveField({ type: "text", placeholder: "CVV" }), true);
  assert.equal(OE.sensitiveField({ type: "text", autocomplete: "one-time-code" }), true);
  assert.equal(OE.sensitiveField({ type: "text", name: "company", placeholder: "Company name" }), false);
  assert.equal(OE.sensitiveField({ type: "text", name: "pwd" }), true);
  assert.equal(OE.sensitiveField({ type: "text", label: "API key" }), true);
  assert.equal(OE.sensitiveField({ type: "text", label: "IBAN" }), true);
  assert.equal(OE.sensitiveField({ type: "email", name: "email" }), false);
});

test("a sign-in code is secret, a zip or promo code is not", () => {
  assert.equal(OE.sensitiveField({ type: "text", name: "code" }), true);
  assert.equal(OE.sensitiveField({ type: "text", label: "Enter the code we sent you" }), true);
  assert.equal(OE.sensitiveField({ type: "text", name: "zip_code" }), false);
  assert.equal(OE.sensitiveField({ type: "text", label: "Promo code" }), false);
  assert.equal(OE.signInField({ type: "text", name: "code" }), true);
  assert.equal(OE.signInField({ type: "text", label: "Postal code" }), false);
});

test("payment frames and secret fields are blacked out in the screenshot", () => {
  assert.equal(OE.paymentFrame("https://js.stripe.com/v3/elements-inner-card.html", ""), true);
  assert.equal(OE.paymentFrame("https://www.youtube.com/embed/x", "Video"), false);
  assert.equal(OE.paymentFrame("", "Secure card payment input frame"), true);
  assert.deepEqual(JSON.parse(JSON.stringify(OE.scaledMasks([{ x: 10, y: 20, w: 100, h: 30 }, { x: "a" }], 0.5))), [
    { x: 5, y: 10, w: 51, h: 16 },
  ]);
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const shot = bg.slice(bg.indexOf("async function screenshot"), bg.indexOf("// ---- Waiting on you"));
  // No masks from the page, no picture.
  assert.ok(shot.includes("!Array.isArray(snap.masks)"));
  assert.ok(shot.includes("ctx.fillRect"));
});

test("knows a sign-in form's fields", () => {
  assert.equal(OE.signInField({ type: "password" }), true);
  assert.equal(OE.signInField({ type: "text", autocomplete: "one-time-code" }), true);
  assert.equal(OE.signInField({ type: "email", autocomplete: "username" }), true);
  assert.equal(OE.signInField({ type: "email", name: "newsletter" }), false);
  assert.equal(OE.signInField({ type: "text", autocomplete: "cc-number" }), false);
});

test("a sign-in field's kind: never a card, bank or key field, whatever its name", () => {
  assert.equal(OE.signInFieldKind({ type: "password" }), "password");
  assert.equal(OE.signInFieldKind({ type: "text", autocomplete: "one-time-code" }), "code");
  assert.equal(OE.signInFieldKind({ type: "text", label: "Enter the code we sent you" }), "code");
  assert.equal(OE.signInFieldKind({ type: "email", autocomplete: "username" }), "email");
  assert.equal(OE.signInFieldKind({ type: "text", autocomplete: "username", name: "login" }), "text");
  assert.equal(OE.signInFieldKind({ type: "tel", name: "phone" }), "phone");
  assert.equal(OE.signInFieldKind({ type: "text", autocomplete: "cc-number" }), null);
  assert.equal(OE.signInFieldKind({ type: "text", name: "cvc" }), null);
  assert.equal(OE.signInFieldKind({ type: "text", label: "Security code" }), null);
  assert.equal(OE.signInFieldKind({ type: "text", label: "IBAN" }), null);
  assert.equal(OE.signInFieldKind({ type: "text", label: "API key" }), null);
  // A checkout that hides the CVV or a card PIN in a password box.
  assert.equal(OE.signInFieldKind({ type: "password", name: "cvv" }), null);
  assert.equal(OE.signInFieldKind({ type: "password", autocomplete: "cc-csc" }), null);
  assert.equal(OE.signInFieldKind({ type: "password", label: "Card PIN" }), null);
  // "Show password" turns the box to text; its autocomplete still says password.
  assert.equal(OE.signInFieldKind({ type: "text", autocomplete: "current-password", name: "password" }), "password");
  assert.equal(OE.signInFieldKind({ type: "text", autocomplete: "new-password" }), "password");
  // A security code they were sent is a sign-in code.
  assert.equal(OE.signInFieldKind({ type: "text", label: "Enter the security code we sent to your phone" }), "code");
  assert.equal(OE.signInFieldKind({ type: "text", name: "otp_input", label: "Security code" }), "code");
});

// A tiny tree for signInAreaOf: nodes with parentElement and contains.
function node(parent = null) {
  const n = { parentElement: parent, contains: (other) => { for (let x = other; x; x = x.parentElement) if (x === n) return true; return false; } };
  return n;
}

test("a sign-in outside any form takes only the fields right around it", () => {
  const body = node();
  const header = node(body);
  const search = node(header);
  const main = node(body);
  const card = node(main);
  const emailRow = node(card);
  const email = node(emailRow);
  const passwordRow = node(card);
  const password = node(passwordRow);
  const footer = node(body);
  const newsletter = node(footer);
  const all = [search, email, password, newsletter];
  const area = OE.signInAreaOf(password, all, body);
  assert.equal(area, card, "the smallest box holding the password and another field");
  assert.deepEqual(all.filter((f) => area.contains(f)).length, 2, "not the search box or the newsletter");
  // A lone code box with nothing near it: just its own box, never the page.
  const lone = node(node(node(node(node(node(node(body)))))));
  const own = OE.signInAreaOf(lone, [lone, search, newsletter], body);
  assert.equal(own, lone.parentElement);
  assert.notEqual(own, body);
  // A password right on the page, next to a site search: it stands alone.
  const onPage = node(body);
  assert.equal(OE.signInAreaOf(onPage, [search, onPage], body), onPage);
});

// A page built of components: each box sits in its own shadow root, inside
// a host element in the page (as on Reddit's sign-in page).
function el(tag, parent = null) {
  const n = { tagName: tag, children: [], parentElement: null, parentNode: parent, shadowRoot: null };
  if (parent) {
    parent.children.push(n);
    if (!parent.host) n.parentElement = parent;
  }
  return n;
}
function shadow(host) {
  const root = { host, children: [], activeElement: null };
  host.shadowRoot = root;
  return root;
}

test("boxes a component shows through its slot come where the slot is", () => {
  const html = el("HTML");
  const host = el("LOGIN-CARD", el("BODY", html));
  const user = el("INPUT", host); // the page's own box, given to the component
  const inside = shadow(host);
  const slot = el("SLOT", inside);
  slot.assignedElements = () => [user];
  const pass = el("INPUT", inside);
  const found = OE.deepFind(html, (x) => x.tagName === "INPUT");
  assert.ok(found.length === 2 && found[0] === user && found[1] === pass, "user box first, where the page shows it");
});

test("a closed component's boxes are found too, where the browser lets the extension in", () => {
  const html = el("HTML");
  const host = el("CARD-FIELD", el("BODY", html));
  const closed = { host, children: [], activeElement: null };
  const card = el("INPUT", closed);
  assert.equal(OE.deepFind(html, (x) => x.tagName === "INPUT").length, 0, "the page alone can't see in");
  // Chrome reads only HTML elements and throws on any other (an SVG icon).
  sandbox.HTMLElement = function HTMLElement() {};
  for (const x of [html, html.children[0], host]) Object.setPrototypeOf(x, sandbox.HTMLElement.prototype);
  const icon = el("svg", html.children[0]);
  sandbox.chrome = {
    dom: {
      openOrClosedShadowRoot: (x) => {
        if (!(x instanceof sandbox.HTMLElement)) throw new TypeError("Error in invocation of dom.openOrClosedShadowRoot(HTMLElement element)");
        return x === host ? closed : null;
      },
    },
  };
  try {
    const found = OE.deepFind(html, (x) => x.tagName === "INPUT");
    assert.ok(found.length === 1 && found[0] === card, "masked like any other box");
    assert.ok(OE.deepFind(html, (x) => x === icon).length === 1, "an SVG icon on the page doesn't fail the look");
    closed.activeElement = card;
    assert.equal(OE.deepActive({ activeElement: host }), card);
  } finally {
    delete sandbox.chrome;
    delete sandbox.HTMLElement;
  }
});

test("sign-in boxes inside components are found, in page order, with their sign-in area", () => {
  const html = el("HTML");
  const body = el("BODY", html);
  const search = el("INPUT", el("HEADER", body));
  const card = el("FORM-CARD", body);
  const userHost = el("FACEPLATE-TEXT-INPUT", card);
  const user = el("INPUT", shadow(userHost));
  const passHost = el("FACEPLATE-TEXT-INPUT", card);
  const pass = el("INPUT", el("DIV", shadow(passHost)));
  const found = OE.deepFind(html, (x) => x.tagName === "INPUT");
  assert.equal(found.length, 3);
  assert.ok(found[0] === search && found[1] === user && found[2] === pass, "in page order");
  assert.equal(OE.composedParent(user), userHost);
  assert.ok(OE.composedContains(card, pass) && !OE.composedContains(userHost, pass));
  const area = OE.signInAreaOf(pass, found, body);
  assert.equal(area, card, "the box holding both components, not the page");
  assert.ok(OE.composedContains(area, user) && !OE.composedContains(area, search));
  // The keyboard is in the password box: the page names only its component.
  passHost.shadowRoot.activeElement = pass;
  assert.equal(OE.deepActive({ activeElement: passHost }), pass);
  assert.equal(OE.deepActive({ activeElement: search }), search);
  // Components inside a <form>: their boxes have no form, and the form
  // around them is their area.
  const form = el("FORM", body);
  const emailHost = el("SL-INPUT", form);
  const email = el("INPUT", el("DIV", el("DIV", shadow(emailHost))));
  const pwHost = el("SL-INPUT", form);
  const pw = el("INPUT", el("DIV", el("DIV", el("DIV", shadow(pwHost)))));
  const inForm = OE.signInAreaOf(pw, [email, pw], body);
  assert.equal(inForm, form);
  assert.ok(OE.composedContains(inForm, email) && OE.composedContains(inForm, pw));
});

test("a checkout form has no sign-in fields; a sign-in form keeps its password past the limit", () => {
  const text = (n) => ({ n, kind: "text" });
  // Card fields are never listed, so what is left has no password or code.
  assert.equal(OE.pickSignInFields([text(1), { n: 2, kind: "email" }], 6).length, 0);
  const signUp = [1, 2, 3, 4, 5, 6, 7].map(text).concat([{ n: 8, kind: "email" }, { n: 9, kind: "password" }, text(10)]);
  const picked = Array.from(OE.pickSignInFields(signUp, 6), (f) => f.n);
  assert.equal(picked.length, 6);
  assert.ok(picked.includes(9), "the password is always asked for");
  assert.deepEqual(picked, [5, 6, 7, 8, 9, 10], "then the fields nearest it, in page order");
  assert.deepEqual(Array.from(OE.pickSignInFields([{ n: 1, kind: "email" }, { n: 2, kind: "password" }], 6), (f) => f.n), [1, 2]);
});

test("a sign-in that asks for the email first is asked for its email, then its password", () => {
  // Vrbo, Google, Microsoft: an email box alone, the password on the next page.
  assert.deepEqual(Array.from(OE.pickSignInFields([{ n: 1, kind: "email" }], 6), (f) => f.n), [1]);
  assert.deepEqual(Array.from(OE.pickSignInFields([{ n: 1, kind: "phone" }], 6), (f) => f.n), [1]);
  assert.deepEqual(Array.from(OE.pickSignInFields([{ n: 1, kind: "text", user: true }], 6), (f) => f.n), [1]);
  // A box that isn't who you are, or an email among other boxes (a newsletter, a checkout), is no sign-in.
  assert.equal(OE.pickSignInFields([{ n: 1, kind: "text" }], 6).length, 0);
  assert.equal(OE.pickSignInFields([{ n: 1, kind: "text" }, { n: 2, kind: "email" }], 6).length, 0);
  // With no password box, one box stands for the form: the one marked as the
  // username (not a newsletter box above it), else the first who-you-are box.
  const anchor = (fields) => Array.from(OE.signInAnchor(fields), (f) => f.n);
  assert.deepEqual(anchor([{ n: 1, kind: "email" }, { n: 2, kind: "email", user: true }]), [2]);
  assert.deepEqual(anchor([{ n: 1, kind: "text" }, { n: 2, kind: "email" }, { n: 3, kind: "phone" }]), [2]);
  assert.deepEqual(anchor([{ n: 1, kind: "text" }]), []);
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  assert.ok(content.includes("OE.signInAnchor(inputs)"), "the page picks its box that way");
});

test("the chat's sign-in form types only on the site it showed, into the boxes it showed", () => {
  assert.equal(OE.sameSite("https://www.vrbo.com/login", "vrbo.com"), true);
  assert.equal(OE.sameSite("https://vrbo.com/login", "www.VRBO.com"), true);
  // The hand-over tab moved on (a redirect): nothing is typed there.
  assert.equal(OE.sameSite("https://evil.example/login", "vrbo.com"), false);
  assert.equal(OE.sameSite("https://vrbo.com.evil.example/", "vrbo.com"), false);
  assert.equal(OE.sameSite("https://vrbo.com/", ""), false);
  assert.equal(OE.sameSite("not a url", "vrbo.com"), false);
  const now = [{ ref: 4, kind: "email", label: "Email" }, { ref: 5, kind: "password", label: "Password" }];
  const match = (given) => Array.from(OE.matchSignInFields(given, now, 6), (m) => `${m.ref}:${m.value}`);
  assert.deepEqual(match([{ ref: 4, kind: "email", label: "Email", value: "a@b.c" }, { ref: 5, kind: "password", label: "Password", value: "pw" }]), ["4:a@b.c", "5:pw"]);
  // A box whose kind or label changed gets nothing; neither does an empty or overlong answer.
  assert.deepEqual(match([{ ref: 5, kind: "password", label: "New password", value: "pw" }]), []);
  assert.deepEqual(match([{ ref: 4, kind: "text", label: "Email", value: "a@b.c" }]), []);
  assert.deepEqual(match([{ ref: 4, kind: "email", label: "Email", value: "" }]), []);
  assert.deepEqual(match([{ ref: 4, kind: "email", label: "Email", value: "x".repeat(301) }]), []);
  // Each box at most once, and all or none: one box that no longer matches
  // (the password box re-rendered) and nothing is typed, not even the email.
  assert.deepEqual(match([{ ref: 4, kind: "email", label: "Email", value: "a" }, { ref: 4, kind: "email", label: "Email", value: "b" }]), []);
  assert.deepEqual(match([{ ref: 4, kind: "email", label: "Email", value: "a@b.c" }, { ref: 5, kind: "password", label: "Enter your password", value: "pw" }]), []);
  assert.deepEqual(match([{ ref: 4, kind: "email", label: "Email", value: "a@b.c" }, { ref: 5, kind: "password", label: "Password", value: "" }]), []);

  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const form = background.slice(background.indexOf("async function handoverForm"), background.indexOf("async function finishHandover"));
  assert.ok(/if \(!OE\.sameSite\(tab\.url, site\)\) return/.test(form), "the background checks the tab's site");
  assert.ok(form.indexOf("OE.sameSite") < form.indexOf('action: "fill"'), "before it sends the fill");
  const fill = content.slice(content.indexOf("function fillSignIn"), content.indexOf("function setValue"));
  assert.ok(fill.indexOf("OE.sameSite(location.href, TOP ? args.site : args.frame_site)") >= 0, "the page (or the frame) checks its own site again");
  assert.ok(fill.indexOf("OE.sameSite") < fill.indexOf("setValue("), "before it types");
  assert.ok(fill.includes("OE.matchSignInFields("), "and types only into boxes that still match");
  assert.ok(fill.indexOf("pairs.length !== given.length") >= 0 && fill.indexOf("pairs.length !== given.length") < fill.indexOf("setValue("), "every box or none");
  // A plain step (the Executive's) can never ask the page to fill.
  const run = background.slice(background.indexOf("async function run("));
  const guard = run.indexOf('if (action === "fill" || action === "pick") return { ok: false');
  assert.ok(guard > 0 && guard < run.indexOf("actOnPage(tab.id, action, args)"), "fill is refused before any step reaches the page");
  // Boxes in a frame: typed only in that one frame, while it is on the site it was.
  assert.ok(form.includes("frame_site: hostOf(frame.url)"), "a frame's fill names the frame's site");
  assert.ok(form.includes("inFrame.some((f) => (f && f.frameId) !== (frame && frame.frameId))"), "all boxes in one frame, or none");
});

test("a page's sign-in fields are listed by number, label and kind, never by what is in them", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const listing = content.slice(content.indexOf("function refOf"), content.indexOf("// What a step acts on"));
  assert.ok(!listing.includes("look();"), "listing them leaves a look's numbers as they were");
  assert.ok(listing.includes("OE.signInFieldKind(") && listing.includes("OE.pickSignInFields(") && listing.includes("OE.signInAreaOf("));
  assert.ok(listing.includes("areas.some((a) => OE.composedContains(a, el))"), "a box with no form: any area holding it, a form around components too");
  assert.ok(!/\.value\b/.test(listing), "never reads a field's value");
  assert.ok(content.includes('return { now: { ok: true, url: location.href, ...found, ...choices, last } };'));
  assert.ok(listing.includes("document.hasFocus() ? OE.deepActive(document) : null"), "says where the keyboard really types");
  assert.ok(listing.includes('OE.deepFind(document.documentElement, (x) => x.tagName === "INPUT", Infinity)'), "finds boxes inside components");
  assert.ok(!content.includes("document.activeElement"), "every key goes to the box the keyboard is in, inside components too");
  const keys = content.slice(content.indexOf("function setValue"), content.indexOf("function click("));
  assert.equal((keys.match(/composed: true/g) || []).length, 2, "typing and Enter are heard outside the component the box is in");
  assert.ok(keys.includes('if (go && el.form && el.tagName === "INPUT") el.form.requestSubmit();'), "Enter sends only a form the box belongs to");
  assert.ok(!keys.includes("OE.composedParent("), "never a form around a component, which sends it itself: once, not twice");
  assert.ok(content.includes("{ key: args.key, code: args.key, bubbles: true, cancelable: true, composed: true }"), "other keys too");
  assert.ok(content.includes("OE.deepFind(document.documentElement, (x) => x.matches(INTERACTIVE) && visible(x), Infinity)"), "Tab goes on to the next box inside components too");
  const masking = content.slice(content.indexOf("function masks()"), content.indexOf("let handBar"));
  assert.ok(!masking.includes("document.querySelectorAll(\"input"), "masks and the sign-in check look inside components too");
  assert.equal((masking.match(/OE\.deepFind\(document\.documentElement[^\n]*, Infinity\)\)/g) || []).length, 4, "with no cap on a mask or a frame");
  assert.ok(!masking.includes('document.querySelectorAll("iframe")'), "card frames inside components are masked too");
  assert.ok(content.includes("el.getRootNode()?.getElementById?.(id) || document.getElementById(id)"), "a label inside the component names its box");
  const naming = content.slice(content.indexOf("function labelOf"), content.indexOf("function nameOf"));
  assert.ok(naming.indexOf('el.getAttribute("placeholder")') < naming.indexOf("hostLabel ||"), "a box's own placeholder before its component's label, as one component may hold several boxes");
  assert.ok(naming.includes('const host = box && el.getRootNode'), "only a box takes its component's label; a button keeps its own text");
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.ok(background.includes('const SHOWS = new Set(["look", "scroll", "point", "fields"]);'), "listing them changes nothing on the page");
});

test("a handed-over sign-in is done only once it has moved to a page with no sign-in form", () => {
  const start = "https://shop.example.com/login?next=/cart";
  assert.equal(OE.pastSignIn(start, "https://shop.example.com/cart", false), true);
  assert.equal(OE.pastSignIn(start, "https://shop.example.com/login?next=/cart#code", false), false);
  assert.equal(OE.pastSignIn(start, "https://shop.example.com/login/verify", true), false);
  assert.equal(OE.pastSignIn(start, "not a url", false), false);
});

test("the Waiting on you bar shows what it waits on as text, never markup", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const bar = content.slice(content.indexOf("function showHandBar"), content.indexOf("async function postHandover"));
  assert.ok(bar.includes("text.textContent = `Waiting on you: "));
  assert.ok(!bar.includes("innerHTML"));
});

test("a button the site drew again since the look is found again when it was the only one like it", () => {
  const here = "https://shop.example.com/deal?step=2";
  // Papa John's redrew its "Add deal to cart" between the look and the click.
  assert.equal(OE.sameAgain({ key: "k", of: 1, url: here }, 1, here), 0);
  // Look-alikes are never told apart by place: a re-sorted list keeps the
  // count and changes which "Add to cart" is which.
  assert.equal(OE.sameAgain({ key: "k", of: 3, url: here }, 3, here), -1);
  assert.equal(OE.sameAgain({ key: "k", of: 2, url: here }, 1, here), -1);
  assert.equal(OE.sameAgain({ key: "k", of: 1, url: here }, 2, here), -1);
  assert.equal(OE.sameAgain({ key: "k", of: 1, url: here }, 0, here), -1);
  // An app that moved to another view (/orders/123 to /orders/456) may show
  // the same "Cancel order" for another order: never found again there.
  assert.equal(OE.sameAgain({ key: "k", of: 1, url: "https://shop.example.com/orders/123" }, 1, "https://shop.example.com/orders/456"), -1);
  assert.equal(OE.sameAgain({ key: "k", of: 1 }, 1, here), -1);
  // The look didn't count them all: not known to be the only one.
  assert.equal(OE.sameAgain({ key: "k", of: null, url: here }, 1, here), -1);
  assert.equal(OE.sameAgain(undefined, 1, here), -1);
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const lookup = content.slice(content.indexOf("function element(ref, use = true)"), content.indexOf("const GONE"));
  assert.ok(lookup.includes("if (el && el.isConnected) return el;"), "the element numbered, while it is on the page");
  assert.ok(lookup.includes("visible(x) && keyOf(x) === was.key"), "else one that is the same, on screen");
  assert.ok(lookup.includes("OE.sameAgain(was, same.length, location.href)"), "on the page it is on now");
  assert.ok(content.includes("url: location.href });"), "the look keeps the page it numbered on");
  assert.ok(
    lookup.indexOf("keys.delete(Number(ref));") > -1 &&
      lookup.indexOf("keys.delete(Number(ref));") < lookup.indexOf("if (el && el.isConnected) return el;"),
    "a number is found again only on its first step after the look, so a retry never clicks a redrawn button twice",
  );
  assert.ok(content.includes("if (use) keys.delete(Number(ref));"), "only a step uses up the finding-again");
  assert.ok(content.includes("const el = element(args.ref, false);"), "a scroll to an element doesn't use it up");
  assert.ok(content.includes('const el = element(args.ref, action !== "point");'), "nor does pointing at one");
  assert.ok(
    content.includes("const target = targetOf(msg.action, msg.args || {}, false);"),
    "naming a held step for its card leaves it for the step after the OK",
  );
  assert.ok(content.includes("if (!labelOf(el).trim()) return null;"), "an element with no name is never found again");
  assert.ok(content.includes("if (key) shown.push([n, key]);"), "the look keeps no key for one with no name");
});

test("knows email and chat sites", () => {
  assert.equal(OE.sendingSite("https://mail.google.com/mail/u/0/#inbox"), true);
  assert.equal(OE.sendingSite("https://app.slack.com/client/T1/C1"), true);
  assert.equal(OE.sendingSite("https://acme.slack.com/messages"), true);
  assert.equal(OE.sendingSite("https://outlook.office.com/mail/"), true);
  assert.equal(OE.sendingSite("https://www.linkedin.com/messaging/thread/1"), true);
  assert.equal(OE.sendingSite("https://www.linkedin.com/feed/"), true);
  assert.equal(OE.sendingSite("https://mail.google.com./"), true);
  assert.equal(OE.sendingSite("https://www.icloud.com/mail/"), true);
  assert.equal(OE.sendingSite("https://www.icloud.com/notes/"), false);
  assert.equal(OE.sendingSite("https://notslack.com/"), false);
  assert.equal(OE.sendingSite("https://www.salesforce.com/"), false);
});

test("never touches the browser's own pages or the extension stores", () => {
  assert.equal(OE.blockedUrl("chrome://settings"), true);
  assert.equal(OE.blockedUrl("file:///etc/passwd"), true);
  assert.equal(OE.blockedUrl("https://chromewebstore.google.com/detail/x"), true);
  assert.equal(OE.blockedUrl("https://chrome.google.com/webstore/x"), true);
  assert.equal(OE.blockedUrl("https://www.salesforce.com/"), false);
  assert.equal(OE.openableUrl("javascript:alert(1)"), false);
  assert.equal(OE.openableUrl("https://example.com/a"), true);
});

test("only a connected https site is an Open Executive", () => {
  const origins = ["https://oe.example.com"];
  assert.equal(OE.onConnected("https://oe.example.com/chat?x=1", origins), true);
  assert.equal(OE.onConnected("https://evil.example.com/", origins), false);
  assert.equal(OE.onConnected("http://oe.example.com/", origins), false);
  assert.equal(OE.onConnected("https://oe.example.com.evil.com/", origins), false);
});

test("a site set up by the browser's administrator counts as connected, with the popup's own first", async () => {
  const storage = (local, managed) => ({
    local: { get: async () => local },
    managed: { get: async () => { if (managed instanceof Error) throw managed; return managed; } },
  });
  sandbox.chrome = { storage: storage({ origins: ["https://mine.example.com"] }, { origins: ["http://localhost:7777", "https://mine.example.com", "http://evil.example.com", 5] }) };
  assert.deepEqual([...(await OE.managedOrigins())], ["http://localhost:7777", "https://mine.example.com"]);
  assert.deepEqual([...(await OE.connectedOrigins())], ["https://mine.example.com", "http://localhost:7777"]);
  // No policy (or a Chrome that has no managed storage): only the popup's.
  sandbox.chrome = { storage: storage({ origins: ["https://mine.example.com"] }, new Error("no managed storage")) };
  assert.deepEqual([...(await OE.connectedOrigins())], ["https://mine.example.com"]);
  sandbox.chrome = { storage: storage({}, {}) };
  assert.deepEqual([...(await OE.connectedOrigins())], []);
  delete sandbox.chrome;
});

test("a dropdown option is found by its text", () => {
  assert.equal(OE.pickOption(["Discovery", "Negotiation"], "negotiation"), 1);
  assert.equal(OE.pickOption(["Closed won", "Closed lost"], "lost"), 1);
  assert.equal(OE.pickOption(["A"], ""), -1);
});

test("the extension asks for nothing past what it uses", () => {
  const manifest = JSON.parse(readFileSync(new URL("../../extension/manifest.json", import.meta.url), "utf8"));
  // "debugger" presses Send in Google Messages. Chrome doesn't allow it as an optional permission.
  assert.deepEqual([...manifest.permissions].sort(), ["alarms", "debugger", "scripting", "storage", "tabGroups", "tabs"]);
  assert.equal(manifest.optional_permissions, undefined);
  assert.equal(manifest.manifest_version, 3);
  // "debugger" is only for pressing Send in Google Messages: nothing else uses it.
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const press = bg.slice(bg.indexOf("const SEND_SPOT"), bg.indexOf("function waitLoaded"));
  const uses = bg.split("chrome.debugger.").length - 1;
  assert.equal(uses, press.split("chrome.debugger.").length - 1);
  assert.ok(uses > 0);
  // The administrator's sites come from Chrome policy, described here.
  assert.deepEqual(manifest.storage, { managed_schema: "managed_schema.json" });
  const schema = JSON.parse(readFileSync(new URL("../../extension/managed_schema.json", import.meta.url), "utf8"));
  assert.deepEqual(Object.keys(schema.properties), ["origins"]);
  for (const name of ["content.js", "shared.js", "texts.js", "popup.js"]) {
    const src = readFileSync(new URL(`../../extension/${name}`, import.meta.url), "utf8");
    assert.ok(!src.includes("chrome.debugger"), name);
  }
});

test("only a plain path opens an Open Executive page", () => {
  assert.equal(OE.pagePath("/knowledge?tab=docs"), "/knowledge?tab=docs");
  assert.equal(OE.pagePath(" /today "), "/today");
  assert.equal(OE.pagePath("/apps"), "/apps");
  for (const walk of ["/x/../api/backend/x", "/./oauth", "/x/..", "/%2e%2e/api", "/x%2fapi", "/x%5capi"]) {
    assert.equal(OE.pagePath(walk), "", walk);
  }
  assert.equal(OE.pagePath("/knowledge?q=a/../b"), "/knowledge?q=a/../b");
  for (const bad of ["/api/account/export", "/oauth/authorize?x=1", "/MCP", "/.well-known/x", "//evil.com", "https://evil.com", "knowledge", "/a b", "/a\\b", "", null, "/" + "x".repeat(600)]) {
    assert.equal(OE.pagePath(bad), "", String(bad));
  }
});

test("clicks and types on email and chat sites only on an approved step", () => {
  const inbox = "https://mail.google.com/mail/u/0/#inbox";
  const waits = OE.sendingStop(inbox, {});
  assert.equal(waits.ok, false);
  assert.equal(waits.sending_site, true);
  assert.equal(waits.url, inbox);
  assert.equal(OE.sendingStop(inbox, { send_ok: "yes" }).sending_site, true);
  assert.equal(OE.sendingStop(inbox, { send_ok: true }), null);
  assert.equal(OE.sendingStop(inbox, { send_ok: true, at: inbox }), null);
  const moved = OE.sendingStop("https://mail.google.com/mail/u/0/#sent", { send_ok: true, at: inbox });
  assert.equal(moved.ok, false);
  assert.equal(moved.sending_site, undefined);
  assert.equal(OE.sendingStop("https://www.salesforce.com/", {}), null);
  // Any other site: a step approved for one page goes only while it is open.
  const page = "https://shop.example/cart";
  assert.equal(OE.sendingStop(page, { at: page }), null);
  const left = OE.sendingStop("https://shop.example/pay", { at: page });
  assert.equal(left.ok, false);
  assert.equal(left.sending_site, undefined);
  // `at` is the tab's address: a frame (a booking widget) acts without it,
  // the background having checked it against the tab.
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  assert.ok(content.includes("const args = TOP ? msg.args : { ...(msg.args || {}), at: undefined };"));
  assert.ok(content.includes("OE.sendingStop(here, args)"));
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.ok(bg.includes("OE.sendingStop(tab.url, args)"));
  const framed = OE.sendingStop("https://widget.opentable.com/book", { ...{ at: page }, at: undefined });
  assert.equal(framed, null);
});

test("an Open Executive page opens in the tab they are working in, never the extension's own window", () => {
  const origin = "https://oe.example.com";
  const tabs = [
    { id: 1, windowId: 9, url: `${origin}/`, active: true, lastAccessed: 500 }, // the extension's own window
    { id: 2, windowId: 3, url: `${origin}/people`, active: false, lastAccessed: 300 },
    { id: 3, windowId: 3, url: "https://crm.example.com/", active: true, lastAccessed: 400 },
    { id: 4, windowId: 5, url: `${origin}/today`, active: true, lastAccessed: 100 },
    { id: 5, windowId: 3, url: "https://other.example.com/", active: false, lastAccessed: 900 },
  ];
  // Their window's front tab is another site: the Open Executive tab they used last.
  assert.equal(OE.workingTab(tabs, origin, { ownWindowId: 9, focusedWindowId: 3 }).id, 2);
  // Without lastAccessed (Chrome before 121): still one in the window they are in.
  const old = tabs.map((t) => ({ ...t, lastAccessed: undefined }));
  assert.equal(OE.workingTab([old[3], ...old], origin, { ownWindowId: 9, focusedWindowId: 3 }).id, 2);
  // In front of them in the window they are in.
  assert.equal(OE.workingTab(tabs, origin, { ownWindowId: 9, focusedWindowId: 5 }).id, 4);
  // Only the extension's own window has one: none of theirs.
  assert.equal(OE.workingTab([tabs[0]], origin, { ownWindowId: 9, focusedWindowId: 3 }), null);
  // Another company's site is never theirs here.
  assert.equal(OE.workingTab(tabs, "https://acme.example.com", { ownWindowId: 9, focusedWindowId: 3 }), null);
});

// ---- The window beside the chat (background.js, with a stand-in `chrome`) ----

function fakeBrowser() {
  const store = {};
  const local = {};
  const wins = new Map([[1, { id: 1, state: "normal", left: 0, top: 0, width: 1000, height: 800, focused: true, tabs: [{ id: 11, active: true, windowId: 1 }] }]]);
  const removed = [];
  let next = 2;
  const tick = () => new Promise((ok) => setTimeout(ok, 1));
  const any = new Proxy(() => {}, {
    get: (_t, key) => (key === "then" ? undefined : key === "addListener" ? () => {} : any),
    apply: () => Promise.resolve(undefined),
  });
  const chrome = {
    storage: {
      session: {
        get: async (keys) => Object.fromEntries((Array.isArray(keys) ? keys : [keys]).map((k) => [k, store[k]])),
        set: async (vals) => void Object.assign(store, vals),
      },
      local: {
        get: async (keys) => Object.fromEntries((Array.isArray(keys) ? keys : [keys]).map((k) => [k, local[k]])),
        set: async (vals) => void Object.assign(local, vals),
      },
      onChanged: any,
    },
    windows: {
      get: async (id) => {
        await tick();
        if (!wins.has(id)) throw new Error("No window");
        return { ...wins.get(id) };
      },
      getLastFocused: async () => ({ ...wins.get(1) }),
      getAll: async () => [...wins.values()].map((w) => ({ ...w })),
      create: async (opts) => {
        await tick();
        const id = next++;
        const win = { id, state: "normal", left: opts.left, top: opts.top, width: opts.width, height: opts.height, focused: false, tabs: [{ id: id * 10, active: true, windowId: id }] };
        wins.set(id, win);
        return { ...win };
      },
      update: async (id, props) => {
        await tick();
        Object.assign(wins.get(id), props);
      },
      onRemoved: { addListener: (fn) => removed.push(fn) },
    },
    tabs: {
      query: async ({ windowId }) => (wins.get(windowId)?.tabs || []).map((t) => ({ ...t })),
      onRemoved: any,
      onActivated: any,
      onUpdated: any,
    },
    alarms: any,
    runtime: any,
  };
  const sandbox = { URL, chrome, setTimeout, clearTimeout, console, importScripts: () => {
    vm.runInContext(rules, sandbox);
    vm.runInContext(src, sandbox);
    vm.runInContext(readFileSync(new URL("../../extension/psl.js", import.meta.url), "utf8"), sandbox);
  } };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8"), sandbox);
  const close = async (id) => {
    wins.delete(id);
    for (const fn of removed) fn(id);
    for (let i = 0; i < 20; i++) await tick();
  };
  return { bg: sandbox, wins, store, local, close };
}

test("texts: one site on and another off keeps Texts on, and a disconnected site's answer is dropped", async () => {
  const { bg, local } = fakeBrowser();
  const both = ["https://a.example.com", "https://b.example.com"];
  await bg.setTextsOn("https://a.example.com", true, both);
  await bg.setTextsOn("https://b.example.com", false, both);
  await bg.setTextsOn("https://a.example.com", true, both);
  await bg.setTextsOn("https://b.example.com", false, both);
  assert.equal(local.textsOn, true);
  // Only b is connected now: a's old "on" goes, and so does Texts.
  await bg.setTextsOn("https://b.example.com", false, ["https://b.example.com"]);
  assert.equal(local.textsOn, false);
  assert.deepEqual({ ...local.textsOnBy }, { "https://b.example.com": false });
});

test("two pages asked for at once open one window beside the chat, and closing it puts theirs back", async () => {
  const { bg, wins, store, close } = fakeBrowser();
  const open = () => bg.oneAtATime(async () => (await bg.sideTab()) || (await bg.makeSideWindow("https://example.com/")));
  await Promise.all([open(), open()]);
  assert.equal(wins.size, 2);
  assert.equal(wins.get(1).width, 500);
  const side = store.sideWindowId;
  assert.equal(wins.get(side).left, 500);
  assert.equal(wins.get(side).width, 500);
  assert.equal(store.sideRestore.width, 1000);
  await close(side);
  assert.equal(wins.get(1).width, 1000);
  assert.equal(store.sideWindowId, null);
});

test("a side window closed unheard still puts their window back", async () => {
  const { bg, wins, store } = fakeBrowser();
  await bg.oneAtATime(() => bg.makeSideWindow("https://example.com/"));
  wins.delete(store.sideWindowId);
  assert.equal(await bg.sideWindowId(), null);
  assert.equal(wins.get(1).width, 1000);
});

function withTabs(fake) {
  const { bg, wins } = fake;
  const all = () => [...wins.values()].flatMap((w) => w.tabs);
  bg.chrome.tabs.get = async (id) => {
    const t = all().find((x) => x.id === id);
    if (!t) throw new Error("No tab");
    return { ...t };
  };
  bg.chrome.tabs.update = async (id, props) => {
    const t = all().find((x) => x.id === id);
    if (props.active) for (const o of wins.get(t.windowId).tabs) o.active = o.id === id;
    return { ...t };
  };
  // Theirs (1, used last), another of theirs with the booking (2), and its own (3).
  wins.get(1).tabs = [{ id: 11, active: true, windowId: 1, title: "TikTok", url: "https://www.tiktok.com/" }];
  wins.set(2, { id: 2, state: "normal", focused: false, tabs: [{ id: 21, active: true, windowId: 2, title: "Payment", url: "https://www.royalcaribbean.com/checkout/payment" }] });
  wins.set(3, { id: 3, state: "minimized", focused: false, tabs: [
    { id: 31, active: false, pinned: true, windowId: 3, title: "Open Executive", url: "https://oe.example.com/" },
    { id: 32, active: true, windowId: 3, title: "Pizza", url: "https://www.papajohns.com/" },
  ] });
  fake.store.ownWindowId = 3;
  fake.store.openedTabs = [21];
  return fake;
}

test("a chat lists the tabs in every window and marks the ones it opened", async () => {
  const { bg } = withTabs(fakeBrowser());
  const out = await bg.run({ action: "tabs", args: { window: "own", every_window: true } }, null);
  assert.equal(out.ok, true);
  const byId = Object.fromEntries(out.tabs.map((t) => [t.id, t]));
  assert.deepEqual(Object.keys(byId).map(Number).sort(), [11, 21, 32]);
  assert.equal(byId[21].window, "yours");
  assert.equal(byId[21].opened_by_executive, true);
  assert.equal(byId[32].window, "its own");
  assert.equal(byId[32].working, true);
  assert.equal(byId[11].opened_by_executive, false);
  // A workflow keeps to its own window.
  const own = await bg.run({ action: "tabs", args: { window: "own" } }, null);
  assert.deepEqual(own.tabs.map((t) => t.id), [32]);
});

test("a tab picked in another window is where that chat's next steps go, never a workflow's", async () => {
  const { bg, wins } = withTabs(fakeBrowser());
  // A workflow can't reach their windows.
  const refused = await bg.run({ action: "switch_tab", args: { window: "own", tab_id: 21 } }, null);
  assert.equal(refused.ok, false);
  const moved = await bg.run({ action: "switch_tab", args: { window: "own", every_window: true, chat: "c1", tab_id: 21 } }, null);
  assert.equal(moved.ok, true);
  assert.equal((await bg.targetTab(true, false, "c1")).id, 21);
  // In front in its window, so a look can show it; their window keeps the focus.
  assert.equal(wins.get(2).tabs[0].active, true);
  assert.equal(wins.get(1).focused, true);
  assert.equal(wins.get(2).focused, false);
  // A workflow's steps (no chat) and another chat's keep to their own window.
  assert.equal((await bg.targetTab(true)).id, 32);
  assert.equal((await bg.targetTab(true, false, "c2")).id, 32);
  // Only for steps in that same window.
  assert.equal((await bg.targetTab(false, true, "c1")).id, 11);
  // Another chat's pick never ends this one's.
  await bg.pick({ id: 11 }, "side", "c2");
  assert.equal((await bg.targetTab(true, false, "c1")).id, 21);
  await bg.pick(null, "", "c2");
  assert.equal((await bg.targetTab(true, false, "c1")).id, 21);
  await bg.pick(null, "", "c1");
  assert.equal((await bg.targetTab(true, false, "c1")).id, 32);
  // The pinned Open Executive tab is never one to work on.
  const pinned = await bg.run({ action: "switch_tab", args: { window: "own", every_window: true, chat: "c1", tab_id: 31 } }, null);
  assert.equal(pinned.ok, false);
});

test("from the window beside the chat, a picked tab takes the next steps and the chat keeps the focus", async () => {
  const { bg, wins, store } = withTabs(fakeBrowser());
  wins.set(4, { id: 4, state: "normal", focused: false, tabs: [{ id: 41, active: true, windowId: 4, title: "Side", url: "https://example.com/" }] });
  store.sideWindowId = 4;
  assert.equal((await bg.targetTab(false, true, "c1")).id, 41);
  const moved = await bg.run({ action: "switch_tab", args: { window: "side", every_window: true, chat: "c1", tab_id: 21 } }, null);
  assert.equal(moved.ok, true);
  assert.equal((await bg.targetTab(false, true, "c1")).id, 21);
  assert.equal(wins.get(2).focused, false);
  // Switching back to a tab of the side window ends the pick.
  await bg.run({ action: "switch_tab", args: { window: "side", every_window: true, chat: "c1", tab_id: 41 } }, null);
  assert.equal((await bg.targetTab(false, true, "c1")).id, 41);
});

test("opening a page ends the chat's pick and marks the page as opened by the Executive", async () => {
  const { bg, wins } = withTabs(fakeBrowser());
  let next = 90;
  bg.chrome.tabs.create = async ({ url, windowId, active }) => {
    const tab = { id: next++, url, windowId, active: !!active, status: "complete", title: "New" };
    if (active) for (const t of wins.get(windowId).tabs) t.active = false;
    wins.get(windowId).tabs.push(tab);
    return { ...tab };
  };
  await bg.run({ action: "switch_tab", args: { window: "own", every_window: true, chat: "c1", tab_id: 21 } }, null);
  assert.equal((await bg.targetTab(true, false, "c1")).id, 21);
  const opened = await bg.run({ action: "open_tab", args: { window: "own", chat: "c1", url: "https://example.com/next" } }, null);
  assert.equal(opened.ok, true);
  assert.equal((await bg.targetTab(true, false, "c1")).id, 90);
  const out = await bg.run({ action: "tabs", args: { window: "own", every_window: true, chat: "c1" } }, null);
  const mine = out.tabs.find((t) => t.id === 90);
  assert.equal(mine.opened_by_executive, true);
  assert.equal(mine.working, true);
  assert.equal(mine.window, "its own");
});

test("the site lists come from site-rules.js, so an operator can change them", () => {
  const box = { URL };
  box.globalThis = box;
  vm.createContext(box);
  vm.runInContext('globalThis.OE_SITE_RULES = { sendingHosts: ["Chat.Example.com"], sendingPaths: [["example.org", "/Inbox"]] };', box);
  vm.runInContext(src, box);
  assert.equal(box.OE.sendingSite("https://chat.example.com/room"), true);
  assert.equal(box.OE.sendingSite("https://example.org/inbox/1"), true);
  assert.equal(box.OE.sendingSite("https://mail.google.com/"), false);
  assert.equal(box.OE.paymentFrame("https://js.stripe.com/frame", ""), false);
  assert.equal(OE.paymentFrame("https://js.stripe.com/frame", ""), true);
});

test("every script list loads site-rules.js before shared.js", () => {
  const read = (f) => readFileSync(new URL(`../../extension/${f}`, import.meta.url), "utf8");
  const manifest = JSON.parse(read("manifest.json"));
  assert.deepEqual(manifest.content_scripts[0].js, ["site-rules.js", "shared.js", "content.js"]);
  assert.match(read("background.js"), /importScripts\("site-rules\.js", "shared\.js", "psl\.js"\)/);
  for (const f of ["background.js", "popup.js"]) {
    assert.doesNotMatch(read(f), /files: \["shared\.js"/, f);
  }
  const html = read("popup.html");
  assert.ok(html.indexOf('src="site-rules.js"') < html.indexOf('src="shared.js"'));
});

test("the extension and the site agree on the steps' version", () => {
  const py = readFileSync(new URL("../../core/openexecutive/api/routes/browser.py", import.meta.url), "utf8");
  assert.equal(Number(/^PROTOCOL = (\d+)$/m.exec(py)?.[1]), OE.PROTOCOL);
});

test("the build stamps your name and version and ships every file", async () => {
  const { options, stamp, build } = await import("../../extension/build.mjs");
  const { mkdtempSync, readdirSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const { join } = await import("node:path");
  assert.throws(() => options(["--version", "v1"], {}), /--version/);
  assert.throws(() => options(["--nope"], {}), /Unknown option/);
  assert.deepEqual(options(["--zip"], { EXTENSION_NAME: "Acme" }).name, "Acme");
  const m = stamp({ name: "Open Executive", version: "0.1", action: { default_popup: "popup.html" } }, { name: "Acme Executive", version: "2.0.1" });
  assert.equal(m.name, "Acme Executive");
  assert.equal(m.version, "2.0.1");
  assert.equal(m.action.default_title, "Acme Executive");
  assert.equal(m.action.default_popup, "popup.html");
  const out = join(mkdtempSync(join(tmpdir(), "oe-ext-")), "dist");
  const done = build({ ...options(["--out", out, "--zip"], {}), version: "9.9.9" });
  const shipped = readdirSync(out).sort();
  const source = readdirSync(new URL("../../extension/", import.meta.url))
    .filter((f) => !["build.mjs", "make-psl.mjs", ".gitignore", "README.md"].includes(f))
    .sort();
  assert.deepEqual(shipped, source);
  assert.equal(JSON.parse(readFileSync(join(out, "manifest.json"), "utf8")).version, "9.9.9");
  assert.equal(readFileSync(done.zip).readUInt32LE(0), 0x04034b50);
});

test("every step answers in time, even one stuck in Chrome, so the tab goes on asking", async () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const ms = Number(/const STEP_MS = (\d+);/.exec(bg)[1]);
  // Below the server's wait for a step (browser_relay.STEP_TIMEOUT_S, 45 s).
  assert.ok(ms > 0 && ms < 45000);
  assert.ok(bg.includes("await withinStepTime((late) => run(msg.step || {}, sender.tab, late))"));
  assert.ok(bg.includes("if (late.on) return"));
  const fn = bg.slice(bg.indexOf("function withinStepTime"), bg.indexOf("chrome.runtime.onMessage.addListener"));
  const box = { setTimeout, clearTimeout, Promise };
  vm.runInNewContext(`${fn.replace(/STEP_MS/g, "20")}; globalThis.withinStepTime = withinStepTime;`, Object.assign(box, { globalThis: box }));
  let seen;
  const stuck = await box.withinStepTime((late) => {
    seen = late;
    return new Promise(() => undefined);
  });
  assert.equal(stuck.ok, false);
  assert.match(stuck.error, /didn't finish/);
  // Told it is late, so it acts on nothing after answering.
  assert.equal(seen.on, true);
  assert.deepEqual(await box.withinStepTime(() => Promise.resolve({ ok: true })), { ok: true });
  // A page Chrome isn't drawing still answers the screenshot's snap.
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const snap = content.slice(content.indexOf('if (msg.type === "snap")'), content.indexOf('if (msg.type === "view")'));
  assert.ok(snap.includes("requestAnimationFrame(() => setTimeout(answer, 30))"));
  assert.ok(snap.includes("setTimeout(answer, 300)"));
});

test("an update or install gives open Open Executive tabs their page script again, so their relay asks for steps", async () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const start = bg.indexOf("chrome.runtime.onInstalled.addListener");
  const block = bg.slice(start, bg.indexOf('const KEEP_ALARM = "oe-keep-connected"'));
  assert.ok(start > 0);
  const run = async (reason, failing = []) => {
    const injected = [];
    const reloaded = [];
    let listener;
    const box = {
      OE,
      connectedOrigins: async () => ["https://app.example.com"],
      chrome: {
        runtime: { onInstalled: { addListener: (fn) => { listener = fn; } } },
        scripting: {
          executeScript: async ({ target, files }) => {
            if (failing.includes(target.tabId)) throw new Error("no access");
            injected.push(target.tabId);
            assert.equal(JSON.stringify(files), JSON.stringify(["site-rules.js", "shared.js", "content.js"]));
          },
        },
        tabs: {
          query: async () => [
            { id: 1, url: "https://app.example.com/chat", active: true },
            { id: 2, url: "https://www.vrbo.com/trips" },
            { id: 3, url: "https://app.example.com/" },
          ],
          reload: async (id) => { reloaded.push(id); },
        },
      },
    };
    box.globalThis = box;
    vm.runInNewContext(block, box);
    listener({ reason });
    await new Promise((done) => setTimeout(done, 10));
    return { injected, reloaded };
  };
  assert.deepEqual(await run("update"), { injected: [1, 3], reloaded: [] });
  assert.deepEqual(await run("install"), { injected: [1, 3], reloaded: [] });
  assert.deepEqual(await run("chrome_update"), { injected: [], reloaded: [] });
  // One that can't take it is reloaded, never the one in front of them.
  assert.deepEqual(await run("update", [1, 3]), { injected: [], reloaded: [3] });
});

test("a page script cut off by an update lets the new one take over", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const guard = content.slice(content.indexOf("if (globalThis.__oeLoaded"), content.indexOf("const OE = globalThis.OE;"));
  const box = { chrome: { runtime: { id: "x" } } };
  box.globalThis = box;
  const loads = () => vm.runInNewContext(`(function () { ${guard} return true; })()`, box);
  assert.equal(loads(), true);
  // Its own copy, still live: the second one stands down.
  assert.equal(loads(), undefined);
  // Cut off (no runtime id): the new one runs.
  box.chrome.runtime = {};
  assert.equal(loads(), true);
});

// ---- Texts: the script on Google Messages (packages/extension/texts.js) ----

function textsHelpers() {
  const box = {};
  box.globalThis = box;
  box.window = box;
  box.top = box;
  vm.createContext(box);
  vm.runInContext(readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8"), box);
  return box.OE_TEXTS;
}

test("texts: the server knows the same own-message prefixes as the script", () => {
  // The script flags "You: …" in these languages; a reply's card stops at the
  // same ones (delegation/texts.py `_YOU`), or the person's own text would
  // show as the other side's.
  const js = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  const py = readFileSync(new URL("../../core/openexecutive/delegation/texts.py", import.meta.url), "utf8");
  const inScript = js.match(/const YOU = \/\^\(([^)]+)\)/);
  const block = py.match(/_YOU = re\.compile\(([\s\S]*?)re\.IGNORECASE/);
  assert.ok(inScript && block);
  const onServer = [...block[1].matchAll(/r"([^"]*)"/g)].map((m) => m[1]).join("").match(/\(([^)]+)\)/);
  assert.ok(onServer);
  assert.deepEqual(onServer[1].split("|").sort(), inScript[1].split("|").sort());
});

test("texts: the first look only counts unread texts from others, later looks count what changed", () => {
  const T = textsHelpers();
  const rows = [
    { key: "1", title: "Sam Lee", snippet: "Running late", unread: true, time: "Now" },
    { key: "2", title: "+1 (555) 010-2000", snippet: "Old news", unread: false },
    { key: "3", title: "Ana", snippet: "You: see you there", unread: true },
  ];
  const first = T.changes(rows, null, 0);
  assert.deepEqual([...first.items.map((i) => i.conversation)], ["1"]);
  assert.equal(first.items[0].sender, "Sam Lee");
  assert.equal(first.items[0].outgoing, false);
  // Nothing changed: nothing new.
  assert.equal(T.changes(rows, first.seen, 1).items.length, 0);
  // A new text in a read conversation, and their own reply, both count once.
  const later = T.changes(
    [
      { key: "2", title: "+1 (555) 010-2000", snippet: "Are you in?", unread: false },
      { key: "3", title: "Ana", snippet: "You: on my way", unread: false },
    ],
    first.seen,
    2,
  );
  const [fromNumber, mine] = later.items;
  assert.equal(fromNumber.number, "+1 (555) 010-2000");
  assert.equal(fromNumber.text, "Are you in?");
  // Only a hint: the words stay as shown, and who it is with stays named.
  assert.equal(mine.outgoing, true);
  assert.equal(mine.text, "You: on my way");
  assert.equal(mine.sender, "Ana");
});

test("texts: a first look tells earlier texts as earlier, new ones first, and each text carries the time the list shows", () => {
  const T = textsHelpers();
  const now = Date.parse("2026-11-25T15:00:00");
  const rows = [
    { key: "old", title: "Sam Lee", snippet: "Can you cover Friday?", unread: true, time: "Nov 10" },
    { key: "wk", title: "Ana", snippet: "Lunch?", unread: true, time: "Mon" },
    { key: "odd", title: "Bo", snippet: "?", unread: true, time: "il y a longtemps" },
    { key: "read", title: "Casey", snippet: "See you then", unread: false, time: "11:00 AM" },
    { key: "gone", title: "Lee", snippet: "Way back", unread: false, time: "Sep 1" },
    { key: "kai", title: "Kai", snippet: "Here", unread: true, time: "5 min" },
  ];
  const first = T.changes(rows, null, now);
  // Unread from the last day is new, and goes first; the rest of the last
  // 30 days goes as earlier (an older server reads that as don't answer).
  // A row the list can't date, or older than 30 days, is left out.
  assert.deepEqual([...first.items.map((i) => i.conversation)], ["kai", "old", "wk", "read"]);
  assert.deepEqual([...first.items.map((i) => i.earlier)], [false, true, true, true]);
  assert.deepEqual([...first.items.map((i) => i.outgoing)], [false, true, true, true]);
  assert.equal(first.items[0].at, new Date(now - 5 * 60000).toISOString());
  assert.equal(first.items[3].at, new Date(Date.parse("2026-11-25T11:00:00")).toISOString());
  // Told once: the next look has nothing new.
  assert.equal(T.changes(rows, first.seen, now + 1000).items.length, 0);
  // Later, a change the list can't date is taken as just now.
  const later = T.changes([{ key: "odd", title: "Bo", snippet: "Still there?", unread: true, time: "" }], first.seen, now);
  assert.equal(later.items[0].at, new Date(now).toISOString());
  // The list's times.
  assert.equal(T.timeOf("Now", now), now);
  assert.equal(T.timeOf("2 hr", now), now - 2 * 3600000);
  assert.equal(T.timeOf("2:15 PM", now), Date.parse("2026-11-25T14:15:00"));
  assert.equal(T.timeOf("11:50 PM", now), Date.parse("2026-11-24T23:50:00"));
  assert.equal(T.timeOf("Yesterday", now), now - 86400000);
  assert.equal(T.timeOf("Dec 20", now), Date.parse("2025-12-20T00:00:00"));
  assert.equal(T.timeOf("", now), null);
});

test("texts: a group's sender is left blank, and the new-conversation link is not a conversation", () => {
  const T = textsHelpers();
  const out = T.changes([{ key: "g", title: "Sam, Ana", snippet: "Pizza?", unread: true, group: true, time: "2 min" }, { key: "s", title: "Smith, John", snippet: "Hi", unread: true, time: "Now" }, { key: "new", title: "x", snippet: "y", unread: true }], null, 0);
  assert.equal(out.items.length, 2);
  assert.equal(out.items[0].is_group, true);
  assert.equal(out.items[0].sender, "");
  // A comma in a name is still one person.
  assert.equal(out.items[1].is_group, false);
  assert.equal(out.items[1].sender, "Smith, John");
  assert.equal(T.keyOf("https://messages.google.com/web/conversations/new"), "");
  assert.equal(T.keyOf("https://messages.google.com/web/conversations/abc%3D1?x=1"), "abc=1");
});

test("texts: the script runs on Google Messages only and ships in the build", () => {
  const manifest = JSON.parse(readFileSync(new URL("../../extension/manifest.json", import.meta.url), "utf8"));
  const entry = manifest.content_scripts.find((c) => c.js.includes("texts.js"));
  assert.deepEqual(entry.matches, ["https://messages.google.com/*"]);
  assert.ok(manifest.description.length <= 132);
  const build = readFileSync(new URL("../../extension/build.mjs", import.meta.url), "utf8");
  assert.match(build, /"texts\.js"/);
  // The background takes texts only from Google Messages, and a send only from a connected Open Executive tab.
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const seen = bg.slice(bg.indexOf('msg.type === "texts_seen"'));
  assert.ok(seen.slice(0, 400).includes("onMessages"));
});

test("texts: one send at a time, and only into the conversation it is for", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.match(bg, /textQueue = run\.catch/);
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  assert.ok(texts.includes("T.keyOf(location.href) !== String(msg.conversation)"));
});

test("texts: the same change reported again keeps its ref", () => {
  const T = textsHelpers();
  const rows = (snippet) => [{ key: "1", title: "Sam Lee", snippet, unread: true, time: "Now" }];
  const a = T.changes(rows("ok"), null, 1000);
  const b1 = T.changes(rows("Running late"), a.seen, 2000);
  // Its answer never came back, so seen wasn't saved: the retry is the same text.
  const b2 = T.changes(rows("Running late"), a.seen, 17000);
  assert.equal(b1.items[0].ref, b2.items[0].ref);
});

test("texts: texts go only to sites with Texts on, and to each of them", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const pass = bg.slice(bg.indexOf("async function passOnTexts"), bg.indexOf("let textQueue"));
  assert.ok(pass.includes("textsOnBy[o] === true"));
  assert.ok(pass.includes("took.size === on.size"));
});

test("texts: the same words again later are a new text", () => {
  const T = textsHelpers();
  const rows = (snippet) => [{ key: "1", title: "Sam Lee", snippet, unread: true, time: "Now" }];
  const a = T.changes(rows("ok"), null, 1000);
  const b = T.changes(rows("You: sure"), a.seen, 2000);
  const c = T.changes(rows("ok"), b.seen, 3000);
  assert.equal(c.items.length, 1);
  assert.notEqual(c.items[0].ref, a.items[0].ref);
});

test("texts: a first look after an update tells what the old version told as earlier, and anything newer as new", () => {
  const T = textsHelpers();
  const now = Date.parse("2026-11-25T15:00:00");
  const rows = [
    { key: "kai", title: "Kai", snippet: "Here", unread: true, time: "5 min" },
    { key: "casey", title: "Casey", snippet: "On my way", unread: true, time: "Now" },
  ];
  // The old version told Kai's text already; Casey's came while it updated.
  const old = T.changes([rows[0]], {}, now - 60000).seen;
  const out = T.changes(rows, null, now, old);
  assert.deepEqual([...out.items.map((i) => [i.conversation, i.earlier])], [["casey", false], ["kai", true]]);
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  assert.ok(texts.includes("const told = !(stored && typeof stored === \"object\") && old && typeof old === \"object\" ? old : null;"));
  assert.ok(texts.includes("await chrome.storage.local.remove(OLD_SEEN_KEY);"));
});

test("texts: rows past the 100 a report carries are told in the next one", () => {
  const T = textsHelpers();
  const now = Date.parse("2026-11-25T15:00:00");
  const rows = Array.from({ length: 150 }, (_, i) => ({ key: `c${i}`, title: `P${i}`, snippet: `Hi ${i}`, unread: false, time: "Mon" }));
  const first = T.changes(rows, null, now);
  assert.equal(first.items.length, 100);
  assert.ok(first.items.every((i) => !("before" in i)));
  const second = T.changes(rows, first.seen, now + 1000);
  assert.equal(second.items.length, 50);
  // Still a first look for them: old texts, never new.
  assert.ok(second.items.every((i) => i.earlier === true));
  assert.equal(T.changes(rows, second.seen, now + 2000).items.length, 0);
});

test("texts: a row the old version told, cut from a full first look, is still earlier when it is told", () => {
  const T = textsHelpers();
  const now = Date.parse("2026-11-25T15:00:00");
  const rows = Array.from({ length: 150 }, (_, i) => ({ key: `c${i}`, title: `P${i}`, snippet: `Hi ${i}`, unread: true, time: "Now" }));
  // The old version told all 150, over two reports.
  const old = T.changes(rows, T.changes(rows, {}, now - 60000).seen, now - 59000).seen;
  const first = T.changes(rows, null, now, old);
  assert.equal(first.items.length, 100);
  assert.ok(first.items.every((i) => i.earlier === true));
  // Told on the next look without the old version's list: still earlier, never answered as new.
  const second = T.changes(rows, first.seen, now + 1000);
  assert.equal(second.items.length, 50);
  assert.ok(second.items.every((i) => i.earlier === true));
  assert.equal(T.changes(rows, second.seen, now + 2000).items.length, 0);
});

test("texts: a cut row that gets a new text goes as new, never as earlier", () => {
  const T = textsHelpers();
  const now = Date.parse("2026-11-25T15:00:00");
  const rows = Array.from({ length: 150 }, (_, i) => ({ key: `c${i}`, title: `P${i}`, snippet: `Hi ${i}`, unread: false, time: "Mon" }));
  const first = T.changes(rows, null, now);
  const cut = rows.findIndex((r) => !first.items.some((i) => i.conversation === r.key));
  assert.ok(cut >= 0);
  rows[cut] = { ...rows[cut], snippet: "Are you coming?", unread: true, time: "Now" };
  const item = T.changes(rows, first.seen, now + 1000).items.find((i) => i.conversation === rows[cut].key);
  assert.equal(item.earlier, false);
  // And a told row that gets a new text after it was cut goes as new too.
  const told = Array.from({ length: 150 }, (_, i) => ({ key: `t${i}`, title: `Q${i}`, snippet: `Yo ${i}`, unread: true, time: "Now" }));
  const old = T.changes(told, T.changes(told, {}, now - 60000).seen, now - 59000).seen;
  const look = T.changes(told, null, now, old);
  const gone = told.findIndex((r) => !look.items.some((i) => i.conversation === r.key));
  told[gone] = { ...told[gone], snippet: "Are you coming?" };
  const fresh = T.changes(told, look.seen, now + 1000).items.find((i) => i.conversation === told[gone].key);
  assert.equal(fresh.earlier, false);
});

test("texts: a sign-in code is never told, now or on a first look", () => {
  const T = textsHelpers();
  const now = Date.parse("2026-11-25T15:00:00");
  for (const code of [
    "AT&T: Your verification code is 482913",
    "Enter 4 8 2 9 1 3 to confirm",
    "Your sign-in code: 123-456",
    "Tap to sign in to your account",
    "Your PIN: 4821",
    "Your code is 1234",
    "123 456 is your Instagram code. Don't share it.", "123456 is your Amazon OTP. Do not share it with anyone.",
    "4821 is your Uber code",
    "482913 is your Bank of America code", "123456 is your Wells Fargo SafePass code",
    "482913 is the code for your account", "482913 - WhatsApp code",
    "482913 is your verification code", "G-482913 is your Google verification code",
    "Your Google code is G-482913", "Use 482913 to verify your account",
    "Your DoorDash verification code is 482913", "Your PlayStation Network verification code is 482913", "Wi-Fi login code: 482913", "Network password 482913 is the code for your account", "Gate pin 482913 is the code for your account", "Network password 482913 is your Microsoft code", "Your network pw 482913 here is your code", "Network pass 482913, your code", "Wifi network password 482913 is your code", "Door code changed, your code is 482913", "Gate code and your code is 482913", "Wifi password, your code is 482913", "Your code for the wifi is 482913", "Wifi code 482913 for the lobby", "Door code changed. Your code is 482913", "Your WiFi access code is 482913. Valid for 24 hours.", "Your Wi-Fi code is 482913", "Your code is 482913. Building code is 4821", "Xfinity WiFi: Your password reset code is 482913", "Your wifi password reset code is 482913", "PlayStation Network: your code is 482913", "Network Solutions code: 482913. Do not share it.", "Your Alarm.com code is 482913", "Enter 482913 to confirm your Wi-Fi account", "Your code is 482913. Never share it, not even with someone at your door",
  ]) assert.equal(T.isSignInCode(code), true, code);
  for (const plain of [
    "Running late, there by 2:30", "Lunch Friday?", "Call me at 4", "Gate code changed",
    "Can we use 2000 from the budget?", "Dress code for the 2026 gala is black tie",
    "Login meeting moved to 1030", "Sign in sheet for the 2026 offsite", "Enter 2026 in the year box",
    "Can't log in to the portal, call me at 555-123-4567", "Please verify the invoice total, it is 12500",
    "zip code 94103", "Can you verify the address? 1600 Amphitheatre Pkwy, 94043",
    "Login meeting moved, dial 4155551234",
    "Gate code is 4821", "Door code 1234#", "The wifi password is 84219375",
    "Apt 1402, the code is on the fridge", "Room 1402, the password is on the fridge",
    "Suite 1200, the door code is on the sign", "Door code is 4821, see you at 7", "Room 1402, wifi password is on the fridge",
    "The code for the gate is 4821", "The gate entry code is 4821", "Garage door opener code is 4821", "Wifi: HomeNet, password 84219375", "Wifi is HomeNet, password 84219375", "Network: HomeNet Password: 84219375", "Gate access code is 4821", "Building access code is 4821", "Enter 4821 at the gate", "The password for the wifi is 84219375", "Gate code for Saturday is 4821, let me know if the code works", "Gate code changed to 4821. Text me if the code doesn't work", "The door code will be 4821, same code as last year", "Gate code is 4821. Text me if the code doesn't work", "Garage code 4821. Same code for the side door", "The gate code is now 4821 (new code)", "The network password is 84219375", "Network password: 84219375", "Gate code 4821, PIN 9999 for the alarm", "The code for the gate is 4821, can you confirm you got it?",
  ]) {
    assert.equal(T.isSignInCode(plain), false, plain);
  }
  const rows = [
    { key: "att", title: "AT&T", snippet: "Your verification code is 482913", unread: true, time: "Now" },
    { key: "kai", title: "Kai", snippet: "Here", unread: true, time: "Now" },
  ];
  const first = T.changes(rows, null, now);
  assert.deepEqual([...first.items.map((i) => i.conversation)], ["kai"]);
  const later = T.changes([{ ...rows[0], snippet: "Your login code is 991234" }], first.seen, now);
  assert.equal(later.items.length, 0);
});

test("texts: Google Messages goes in the Open Executive tab group, and is never a page a step works on", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const keep = bg.slice(bg.indexOf("async function keepTexts"), bg.indexOf("const TEXTS_ALARM"));
  assert.ok(keep.includes("await intoGroup(have)"));
  assert.ok(keep.includes("if (tab) await intoGroup(tab)"));
  assert.ok(!keep.includes("pinned: true"));
  // Only its own tab: the one it opened, or the one in its own window.
  assert.ok(keep.includes("have.id === textsTabId || (id !== null && have.windowId === id)"));
  const own = bg.slice(bg.indexOf("async function ownTab"), bg.indexOf("// ---- Its window beside the chat"));
  assert.ok(own.includes("!onMessages(t.url)"));
  assert.ok(bg.includes("if (own) tabs = tabs.filter((t) => !t.pinned && !onMessages(t.url)"));
  assert.ok(bg.includes("tab.pinned || onMessages(tab.url)"));
});

test("texts: the press waits for the debugging bar, presses only where the button is, and once more only if it missed", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const spot = bg.slice(bg.indexOf("const SEND_SPOT"), bg.indexOf("async function readSpot"));
  assert.ok(spot.includes("document.elementFromPoint(x, y)"));
  const settle = bg.slice(bg.indexOf("async function sendSpot"), bg.indexOf("async function pressAt"));
  assert.ok(settle.includes("if (now && now.h < start.h) break;"));
  assert.ok(settle.includes("spot.hit"));
  assert.ok(settle.includes("if (same >= 2) return spot;"));
  const press = bg.slice(bg.indexOf("async function pressInTab"), bg.indexOf("function waitLoaded"));
  // Again only when the words are still in the box and the button moved.
  assert.ok(press.includes("after.full && (after.x !== spot.x || after.y !== spot.y) && (await staysFull(target, at))"));
  assert.ok(press.includes("if (again && again.full) await pressAt(target, again);"));
});

test("texts: the press shows Google Messages without taking the focus, and focuses it only for one last press", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const press = bg.slice(bg.indexOf("async function pressInTab"), bg.indexOf("function waitLoaded"));
  // Shown once attached (so the box can be unfocused at once), put back after detaching.
  assert.ok(press.indexOf("await showForPress(now, target)") > press.indexOf("chrome.debugger.attach"));
  assert.ok(press.indexOf("await showForPress(now, target)") < press.indexOf("await sendSpot(target, at)"));
  assert.ok(press.lastIndexOf("await putBack(now, back)") > press.indexOf("chrome.debugger.detach"));
  const show = bg.slice(bg.indexOf("async function showForPress"), bg.indexOf("async function focusForPress"));
  // Never focused: what the person types stays in their own window.
  assert.ok(show.includes('{ state: "normal", focused: false }') && show.includes("{ active: true }"));
  assert.ok(!show.includes("focused: true"));
  // What was changed is put back even when a step fails part way.
  assert.ok(show.indexOf("const back =") < show.indexOf("try {") && show.includes("return back;"));
  // Focus only when the words are still in the box after the press, and it goes straight back.
  const last = press.slice(press.indexOf("if (back && !back.focused && after"));
  // The spot is found before the focus is taken; with the focus held, one reading, the press, and back.
  assert.ok(last.indexOf("const last = await sendSpot(target, at, false);") < last.indexOf("focusForPress(back, target)"));
  assert.ok(last.indexOf("check.x === last.x && check.y === last.y) await pressAt(target, check);") > last.indexOf("focusForPress(back, target)"));
  assert.ok(last.indexOf("await putBack(now, back);") > last.indexOf("await pressAt(target, check)"));
  const focus = bg.slice(bg.indexOf("async function focusForPress"), bg.indexOf("async function putBack"));
  // A slow clear never gets a second press: the box must stay full for ~3 s first.
  assert.ok(press.includes("after.full && (await staysFull(target, at))"));
  const stays = bg.slice(bg.indexOf("async function staysFull"), bg.indexOf("async function pressInTab"));
  assert.ok(stays.includes("if (!now || now.at !== at || !now.full) return false;") && stays.includes("i < 10"));
  // Never from another app (no Chrome window in front), which the focus couldn't go back to.
  assert.ok(focus.includes("if (!before || before.id === back.windowId) return false;"));
  assert.ok(focus.indexOf("return false;") < focus.indexOf("{ focused: true }"));
  assert.ok(last.includes("if (await focusForPress(back, target)) {"));
  assert.ok(focus.indexOf("{ expression: UNFOCUS }") < focus.indexOf("{ focused: true }"));
  assert.ok(focus.lastIndexOf("{ expression: UNFOCUS }") > focus.indexOf("{ focused: true }"));
  assert.ok(press.includes("after.full"));
  const back = bg.slice(bg.indexOf("async function putBack"), bg.indexOf("async function pressInTab"));
  // Left alone when it was in front already, put back once, and left where they are if they went to it.
  assert.ok(back.includes("if (!back || back.done) return;"));
  // In their own window in front, only their tab comes back.
  assert.ok(back.includes("if (back.tabId !== null && now && now.active) await chrome.tabs.update(back.tabId, { active: true })"));
  // Switching tabs under them takes the focus off the box holding the text straight away.
  assert.ok(show.indexOf("{ expression: UNFOCUS }") > show.indexOf("chrome.tabs.update(tab.id, { active: true })"));
  assert.ok(show.indexOf("{ expression: UNFOCUS }") < show.indexOf("await pause(400)"));
  assert.ok(back.includes("if (!win || (win.focused && !back.tookFocus)) return;"));
  assert.ok(back.includes('{ state: "minimized" }') && back.includes("back.focusedId") && back.includes("back.done = true;"));
  // A workflow step keeps working on the page that was showing while the press shows Messages.
  assert.ok(show.indexOf("pressShowing = { windowId: win.id, tabId: back.tabId, messagesId: tab.id };") < show.indexOf("chrome.tabs.update(tab.id, { active: true })"));
  assert.ok(back.indexOf("pressShowing = null;") < back.indexOf("chrome.tabs.update(back.tabId"));
  // A tab made active during the press is never put back behind the earlier one.
  assert.ok(back.includes("if (back.tabId !== null && shown && shown.active) await chrome.tabs.update(back.tabId, { active: true })"));
  assert.ok(!/\n  if \(back\.tabId !== null\) await chrome\.tabs\.update/.test(back));
  // The person went to the window: a workflow step keeps to the page that was showing.
  assert.ok(back.indexOf("if (!win || (win.focused && !back.tookFocus)) return;") < back.lastIndexOf("pressShowing = null;"));
  // Another tab made active in that window ends it.
  assert.ok(bg.includes("if (pressShowing && pressShowing.windowId === windowId && tabId !== pressShowing.messagesId) pressShowing = null;"));
  // One count for the press and an away screenshot: only the last to let go puts the window down.
  assert.ok(show.includes("if (!back.focused) holdShown(win.id, back.minimized);"));
  assert.ok(back.includes("const minimize = releaseShown(back.windowId);") && back.includes("if (minimize) await chrome.windows.update(back.windowId, { state: \"minimized\" })"));
  const shot = bg.slice(bg.indexOf("async function ownScreenshot"), bg.indexOf("async function ownScreenshot") + 1400);
  assert.ok(shot.includes("win.state !== \"minimized\" && !shownFor.has(win.id)"));
  assert.ok(shot.includes("holdShown(win.id, lifted);") && shot.includes("if (releaseShown(win.id)) {"));
  const own = bg.slice(bg.indexOf("async function ownTab"), bg.indexOf("async function ownTab") + 900);
  assert.ok(own.includes("return work.find((t) => t.active) || before || work[work.length - 1] || null;"));
  // A press as a real mouse makes it: the left button held while pressed.
  const at = bg.slice(bg.indexOf("async function pressAt"), bg.indexOf("async function showForPress"));
  assert.ok(at.includes('buttons: type === "mousePressed" ? 1 : 0') && at.includes('pointerType: "mouse"'));
});

test("texts: off forgets what was seen, so on again is a first look", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  assert.ok(texts.includes("await chrome.storage.local.remove(SEEN_KEY);"));
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.ok(bg.includes('await chrome.storage.local.remove(["textsSeen", "textsSeen2"]);'));
  assert.ok(texts.includes('const SEEN_KEY = "textsSeen2";'));
});

test("texts: once Send is pressed a missing answer is unsure, and a new number picks only its Send-to choice", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  assert.match(texts, /if \(!went\) return \{ ok: false, unsure: true/);
  assert.ok(!texts.includes("mw-contact-row button"));
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  assert.ok(content.includes('ok ? "sent" : unsure ? "unsure" : "failed"'));
});

test("texts: new texts count as seen only once the site took them", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  const report = texts.slice(texts.indexOf("async function report"), texts.indexOf("let timer = null"));
  const send = report.indexOf('type: "texts_seen"');
  const save = report.lastIndexOf("await keepSeen(seen)");
  assert.ok(send > 0 && save > send);
  assert.ok(report.includes("(answer && answer.ok === true) || !items.length"));
  assert.ok(!report.includes("[SEEN_KEY]: out.seen"));
});

test("texts: a change in pairing is reported at once, not held for the once-a-minute report", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  const report = texts.slice(texts.indexOf("async function report"), texts.indexOf("let timer = null"));
  assert.ok(report.includes("const wait = isPaired === lastPaired ? 60000 : 10000;"));
  assert.ok(report.includes("!items.length && !force && now - lastReport < wait"));
  assert.ok(report.includes("else if ((answer && (answer.ok === true || answer.nobody === true)) || ++fastTries >= 6) {"));
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.ok(bg.includes("nobody: tabs.length === 0"));
  assert.ok(report.indexOf("lastPaired = isPaired;") > report.indexOf('type: "texts_seen"'));
});

test("texts: a send goes to the live tab, takes over only when none is, and a Use here tab never reports", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  const body = texts.slice(texts.indexOf("async function send(msg)"), texts.indexOf("chrome.runtime.onMessage.addListener((msg, sender, reply)"));
  const take = body.indexOf("takeOver.click();");
  assert.ok(body.indexOf("if (takeOver && msg.mayTakeOver !== true) return") < take);
  // It waits for the page to show either Use here or a box before deciding.
  assert.ok(body.indexOf("() => elsewhere() || first(document, COMPOSE)") < body.indexOf("const takeOver = elsewhere();"));
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const one = bg.slice(bg.indexOf("async function sendOneText"), bg.indexOf("function waitLoaded"));
  assert.ok(one.includes("const live = await liveMessagesTab();") && one.includes("mayTakeOver: live.allElsewhere && !(await liveMessagesTab(tab.id)).tab"));
  assert.ok(one.indexOf("const live = await liveMessagesTab();") < one.indexOf('{ type: "texts_busy" }'));
  // A tab that didn't answer may be the live one: no take-over then.
  const live = bg.slice(bg.indexOf("async function liveMessagesTab"), bg.indexOf("async function sendOneText"));
  assert.ok(live.includes("if (!ping || !ping.ok || ping.elsewhere !== true) allElsewhere = false;"));
  assert.ok(live.includes(".filter((t) => t.id !== skipId)"));
  assert.ok(take > 0 && take < body.indexOf("if (!paired())") && take < body.indexOf("const box = await waitFor(() => first(document, COMPOSE), 15000)"));
  const report = texts.slice(texts.indexOf("async function report"), texts.indexOf("let timer = null"));
  // A Use here tab reads nothing and says it isn't live, and only when no tab is.
  assert.ok(report.includes("const isPaired = !away && paired();"));
  assert.ok(report.includes("elsewhere: away }"));
  const bgSeen = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.ok(bgSeen.includes("if (away && (await liveMessagesTab()).tab) return { ok: true };"));
  assert.ok(bgSeen.includes("items: !away && Array.isArray(msg.items)"));
  assert.ok(texts.includes('[contenteditable="true"][role="textbox"]'));
  // Send presses the Send button that is on screen, never the hidden inline one.
  const pick = texts.slice(texts.indexOf("function sendButton()"), texts.indexOf("function outgoingBubbles()"));
  assert.ok(pick.includes("b.getClientRects().length > 0"));
  assert.ok(pick.includes('if (shown.length) return shown.find((b) => !b.disabled) || null;'));
  assert.ok(texts.includes("const button = await waitFor(() => sendButton(), 2000);"));
  // The same-conversation check sits between the wait and the click.
  const w = texts.indexOf("const button = await waitFor(() => sendButton(), 2000);");
  const g = texts.indexOf("// Right before Send: still the same conversation");
  const c = texts.indexOf("const spot = button && button.getBoundingClientRect();");
  assert.ok(w < g && g < c && !texts.slice(g, c).includes("await"));
  assert.ok(!texts.includes("first(document, SEND)"));
  // The live page draws an editable div; it must be looked for before any textarea.
  const compose = texts.slice(texts.indexOf("const COMPOSE = ["));
  assert.ok(compose.indexOf(`[data-e2e-message-input-box][contenteditable="true"]`) < compose.indexOf(`"textarea`));
});

test("texts: a send never takes the person's own tab from under a half-typed text", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const one = bg.slice(bg.indexOf("async function sendOneText"), bg.indexOf("function waitLoaded"));
  assert.ok(one.indexOf('{ type: "texts_busy" }') > 0 && one.indexOf('{ type: "texts_busy" }') < one.indexOf("chrome.tabs.update(tab.id, { url })"));
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  assert.ok(texts.includes('msg.type === "texts_busy"'));
});

test("texts: Google Messages never reopens a window the person closed", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const keep = bg.slice(bg.indexOf("async function keepTexts"), bg.indexOf("const TEXTS_ALARM"));
  const guard = keep.indexOf("if (stayConnected === false || ownClosed === true || !(await chrome.tabs.query({})).length) return null;");
  assert.ok(guard > 0 && guard < keep.indexOf("makeOwnWindow(MESSAGES)"));
});

test("texts: the conversation is checked again right before Send", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  const body = texts.slice(texts.indexOf("async function send(msg)"), texts.indexOf("chrome.runtime.onMessage.addListener((msg, sender, reply)"));
  const check = body.indexOf("if (!key || T.keyOf(location.href) !== key || !box.isConnected)");
  assert.ok(check > body.indexOf("setValue(box, text)") && check < body.indexOf('type: "texts_press"'));
});

test("texts: Send is a real press, only in the tab and conversation the send was handed", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const press = bg.slice(bg.indexOf("async function pressInTab"), bg.indexOf("function waitLoaded"));
  assert.ok(press.includes("if (!tab || !pressing || tab.id !== pressing.tabId) return { ok: false };"));
  // The conversation checked is the one the send was handed, not what the page says.
  assert.ok(press.includes("const conversation = pressing.conversation;"));
  // The button is found again after attaching (the debugging bar moves it), and the click goes there.
  assert.ok(press.indexOf("const spot = await sendSpot(target, at);") > press.indexOf("chrome.debugger.attach"));
  assert.ok(press.includes("await pressAt(target, spot);") && bg.includes("x: spot.x,") && bg.includes("y: spot.y,"));
  // The page is checked in the same reading as the spot that gets clicked, and a new number must stay on its conversation.
  assert.ok(bg.includes("at: location.origin + location.pathname") && bg.includes("if (spot && spot.at !== at) return null;"));
  assert.ok(press.includes("const spot = await sendSpot(target, at);"));
  assert.ok(press.includes("if (!conversation && !/\\/web\\/conversations\\/(?!new$)[^/]+$/.test(at)) return { ok: false };"));
  // A press that started may have gone, even if a later step failed.
  assert.ok(press.indexOf("started = true;") < press.indexOf("await pressAt(target, spot);") && press.includes("return { ok: false, maybe: started };"));
  assert.ok(press.includes("endsWith(`/${encodeURIComponent(conversation)}`)"));
  assert.ok(press.includes("await chrome.debugger.detach(target)"));
  assert.ok(press.indexOf("finally") < press.indexOf("chrome.debugger.detach"));
  const one = bg.slice(bg.indexOf("async function sendOneText"), bg.indexOf("async function pressInTab"));
  assert.ok(one.includes("pressing = { tabId: tab.id, conversation: key };") && one.includes("pressing = null;"));
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  // No page-made press is left: Google Messages ignores those.
  assert.ok(!texts.includes("button.click()") && !texts.includes("pressEnter"));
  // A failed press clears the box and says nothing went.
  const fail = texts.slice(texts.indexOf("if (pressed && pressed.ok !== true && pressed.maybe !== true) {"), texts.indexOf("// From here on Send is pressed"));
  assert.ok(fail.length > 0);
  assert.ok(fail.indexOf('if (box.isConnected) setValue(box, "");') < fail.indexOf("return {"));
  assert.ok(fail.includes("Nothing went.") && !fail.includes("unsure"));
  // Sent only when the box emptied and the text shows as a new bubble.
  assert.ok(texts.includes("return emptied && now.length > before && now.slice(before).some((t) => t.includes(want)) ? true : null;"));
});

test("texts: a Google Messages page that never answered fails the send, never unsure", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  assert.ok(bg.includes('if (!ready) return { ok: false, error: "Google Messages didn\'t load. Nothing went." };'));
});

test("texts: a new number is sent to only through its own Send-to choice, never Enter", () => {
  const texts = readFileSync(new URL("../../extension/texts.js", import.meta.url), "utf8");
  const start = texts.slice(texts.indexOf("async function startConversation"), texts.indexOf("async function send("));
  assert.ok(!start.includes("pressEnter"));
  assert.ok(start.includes("T.sameNumber(textOf(el), number)"));
  assert.ok(!start.includes("mw-contact-selector-button"));
});

test("texts: the Send-to choice must show the same number, not one containing it", () => {
  const T = textsHelpers();
  assert.equal(T.sameNumber("Send to +1 (555) 010-0123", "5550100123"), true);
  assert.equal(T.sameNumber("Send to 0555 010 0123", "+1 555 010 0123"), true);
  assert.equal(T.sameNumber("Send to +1 555 010 01234", "555 010 0123"), false);
  assert.equal(T.sameNumber("Send to 12", "12"), false);
  assert.equal(T.sameNumber("", ""), false);
});

test("a click at a point reaches the control inside a page's components", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const fn = content.slice(content.indexOf("function elementAt"), content.indexOf("function element(ref, use = true)"));
  const button = { tagName: "BUTTON" };
  const inner = { tagName: "DIV", shadowRoot: { elementFromPoint: () => button } };
  const host = { tagName: "WDPR-DATE-PICKER", shadowRoot: { elementFromPoint: () => inner } };
  const plain = { tagName: "A" };
  let at = host;
  const box = { document: { elementFromPoint: () => at }, Number, bar: null };
  vm.runInNewContext(`${fn}; globalThis.elementAt = elementAt;`, Object.assign(box, { globalThis: box }));
  assert.equal(box.elementAt(5, 5), button);
  at = plain;
  assert.equal(box.elementAt(5, 5), plain);
  // A component that names only itself there stays the element.
  const self = { tagName: "X-ONE" };
  self.shadowRoot = { elementFromPoint: () => self };
  at = self;
  assert.equal(box.elementAt(5, 5), self);
  // Its click is heard outside the component, as a person's is.
  assert.ok(content.includes("{ bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, view: window }"));
});

test("a sign-in box with no form is sent by its own button, never another way to sign in", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const fill = content.slice(content.indexOf("function fillSignIn"), content.indexOf("function sendForm"));
  assert.ok(fill.includes("after: () => sendForm(last)"), "the chat's fill sends what was typed");
  const send = content.slice(content.indexOf("function sendForm"), content.indexOf("function setValue"));
  assert.ok(send.includes("if (el.form) {"), "Enter for a box its form owns");
  assert.ok(send.includes("all.find(sends) || (depth < 4 ? all.find(says) : undefined)"), "a submit button first; one that only says so near the box");
  assert.ok(send.includes('b.getAttribute("type") === "submit"'), "only a written submit type, not a bare <button>");
  assert.ok(!send.includes('b.type === "submit"'), "a bare <button> (an eye toggle) is not a submit button");
  assert.ok(send.includes("google|apple|microsoft|facebook|passkey"), "never Continue with Google and the like");
  const other = new RegExp(send.match(/const other = \/(.+)\/i;/)[1], "i");
  for (const ok of ["Sign in to Shopify", "Log in to Lessons", "Continue", "Verify"]) assert.ok(!other.test(ok), ok);
  for (const no of ["Continue with Google", "Show password", "Resend code", "Sign up", "Continue shopping", "Forgot password?"]) assert.ok(other.test(no), no);
  assert.ok(send.includes("show|hide|forgot"), "never Show password or Forgot password");
  assert.ok(send.includes("&& !x.form &&"), "never another form's button");
  assert.ok(send.includes("off() ? pressEnter(el) : click(go)"), "a button still disabled gets Enter instead");
});

test("a hand-over asked in the chat stays in the background until they ask to see it", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const hand = bg.slice(bg.indexOf("async function handOver("), bg.indexOf("async function bringUp"));
  assert.ok(hand.includes("if (args.front !== false) await bringUp(tab);"), "asked in the chat, the page stays where it is");
  assert.ok(!hand.includes("chrome.windows.update"), "nothing else brings it up");
  const show = bg.slice(bg.indexOf("async function showHandover"), bg.indexOf("async function handoverForm"));
  assert.ok(show.includes("all[t].id === id") && show.includes("await bringUp(tab);"), "only the tab of that hand-over, by its id");
  assert.ok(bg.includes('if (action === "hand_over_show") return await showHandover(args, origins);'));
});

// ---- Tidying up the tabs it opened ----

function withMaking(fake) {
  const { bg, wins } = withTabs(fake);
  let next = 90;
  bg.chrome.tabs.create = async ({ url, windowId, active }) => {
    const tab = { id: next++, url, windowId, active: !!active, status: "complete", title: "New" };
    if (active) for (const t of wins.get(windowId).tabs) t.active = false;
    wins.get(windowId).tabs.push(tab);
    return { ...tab };
  };
  const removed = [];
  bg.chrome.tabs.remove = async (ids) => {
    for (const id of Array.isArray(ids) ? ids : [ids]) {
      removed.push(id);
      for (const w of wins.values()) w.tabs = w.tabs.filter((t) => t.id !== id);
    }
  };
  return { ...fake, removed };
}

test("a workflow run's tabs close when it ends, never a page of theirs it went to", async () => {
  const { bg, removed } = withMaking(fakeBrowser());
  await bg.run({ action: "open_tab", args: { window: "own", run: "r1", url: "https://example.com/a" } }, null);
  await bg.run({ action: "open_tab", args: { window: "own", run: "r1", url: "https://example.com/b" } }, null);
  // Another run's tab stays.
  await bg.run({ action: "open_tab", args: { window: "own", run: "r2", url: "https://example.com/c" } }, null);
  // Going to a page in a tab it already had opens nothing new.
  await bg.run({ action: "navigate", args: { window: "own", run: "r1", url: "https://example.com/d" } }, null);
  const out = await bg.run({ action: "close_run", args: { run: "r1" } }, null);
  assert.equal(out.ok, true);
  assert.equal(out.closed, 2);
  assert.deepEqual(removed.sort(), [90, 91]);
  // Their own tabs and the pinned Open Executive tab are never closed.
  assert.ok(!removed.includes(11) && !removed.includes(21) && !removed.includes(31) && !removed.includes(32));
  // Said twice: nothing more.
  assert.equal((await bg.run({ action: "close_run", args: { run: "r1" } }, null)).closed, 0);
});

test("a quiet chat's tabs close after an hour, unless they are looking at it or it waits on a card", async () => {
  const { bg, wins, removed, store } = withMaking(fakeBrowser());
  await bg.run({ action: "open_tab", args: { window: "own", chat: "c1", url: "https://example.com/a" } }, null);
  await bg.run({ action: "open_tab", args: { window: "own", chat: "c2", url: "https://example.com/b" } }, null);
  // c2's step waits on a card: kept for a day.
  await bg.noteStep("chat:c2", null, true);
  // A new tab in their window, which they are looking at.
  await bg.run({ action: "open_tab", args: { chat: "c3", url: "https://example.com/c" } }, null);
  const now = Date.now();
  await bg.tidyIdle(now + 30 * 60 * 1000);
  assert.deepEqual(removed, []);
  await bg.tidyIdle(now + 61 * 60 * 1000);
  assert.deepEqual(removed, [90]);
  assert.ok(wins.get(1).tabs.some((t) => t.id === 92), "the tab in front of them stays");
  assert.equal(store.tidyTabs["chat:c3"], undefined, "and is theirs now");
  await bg.tidyIdle(now + 47 * 60 * 60 * 1000);
  assert.deepEqual(removed, [90]);
  await bg.tidyIdle(now + 49 * 60 * 60 * 1000);
  assert.deepEqual(removed.sort(), [90, 91]);
});

test("a tab another run went on to use stays open until that run ends too", async () => {
  const { bg, removed } = withMaking(fakeBrowser());
  await bg.run({ action: "open_tab", args: { window: "own", run: "rB", url: "https://example.com/b" } }, null);
  // Run A goes to a page in the tab in front of its window: B's.
  await bg.run({ action: "navigate", args: { window: "own", run: "rA", url: "https://example.com/form" } }, null);
  assert.equal((await bg.run({ action: "close_run", args: { run: "rB" } }, null)).closed, 0);
  assert.deepEqual(removed, []);
  assert.equal((await bg.run({ action: "close_run", args: { run: "rA" } }, null)).closed, 1);
  assert.deepEqual(removed, [90]);
  // A page of its own window it didn't open (32 was there before) is never filed under a run.
  const { bg: bg2, removed: removed2 } = withMaking(fakeBrowser());
  await bg2.run({ action: "navigate", args: { window: "own", run: "rC", url: "https://example.com/x" } }, null);
  assert.equal((await bg2.run({ action: "close_run", args: { run: "rC" } }, null)).closed, 0);
  assert.deepEqual(removed2, []);
});

test("a tab they took out of the Open Executive group is theirs and stays open", async () => {
  const { bg, wins, removed } = withMaking(fakeBrowser());
  bg.chrome.tabGroups = { query: async () => [] };
  await bg.run({ action: "open_tab", args: { window: "own", run: "r1", url: "https://example.com/a" } }, null);
  await bg.run({ action: "open_tab", args: { window: "own", run: "r1", url: "https://example.com/b" } }, null);
  for (const t of wins.get(3).tabs) t.groupId = t.id === 90 ? -1 : 7;
  assert.equal((await bg.run({ action: "close_run", args: { run: "r1" } }, null)).closed, 1);
  assert.deepEqual(removed, [91]);
});

test("tidying runs on the one-minute alarm, never one made again at each start", () => {
  const bg = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const keep = bg.slice(bg.indexOf("chrome.alarms.onAlarm.addListener((alarm) => {\n  if (alarm.name !== KEEP_ALARM)"));
  assert.match(keep.slice(0, 200), /tidyIdle\(\)/);
  assert.equal((bg.match(/chrome\.alarms\.create\(/g) || []).length, 2, "only the keep-connected and texts alarms");
});

test("a frame inside the page is read and acted on through its own numbers, never a payment provider's", () => {
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  // A frame answers only what is asked of it alone, and only steps.
  assert.ok(content.includes('if (TOP ? msg && msg.frame === true : !msg || msg.frame !== true || !["act", "name", "signin", "focus"].includes(msg.type))'));
  // The relay and texts run only on the page itself.
  assert.ok(content.includes("if (TOP) void textsLoop();"));
  // A message to the whole tab goes to the page itself, not to its frames.
  assert.ok(background.includes("chrome.tabs.sendMessage(tabId, msg, { frameId: 0 })"));
  const frames = background.slice(background.indexOf("function readableFrame"), background.indexOf("async function sendToFrame"));
  assert.ok(frames.includes("OE.paymentFrame(url, \"\")") && frames.includes("!readableFrame(v.url, origins)"), "card frames are never read");
  assert.ok(frames.includes("r.frameId === 0"), "the page itself isn't one of its frames");
  // Numbers run on from the page's: one number names one element.
  assert.ok(content.includes("let n = refBase;"));
  assert.ok(content.includes("if (!TOP && refBase !== base) {"), "a frame numbers in the block it was given");
  // A key when the cursor is in a frame: the page says so instead of pressing
  // it on the frame element; a frame says whether the cursor is on a box in it
  // (only to the background), and only the frame whose cursor is on a box,
  // not one around it, gets the key; none, and it says to click the box first.
  assert.ok(content.includes("return { now: TOP ? { ok: false, in_frame: true, frame_src: String(el.src || \"\") } : { ok: false, error: \"Click the box first, then press the key.\" } };"));
  const focusMsg = content.slice(content.indexOf('if (msg.type === "focus")'), content.indexOf('if (msg && msg.type === "texts_post")'));
  assert.ok(focusMsg.includes("if (_sender.id !== chrome.runtime.id || _sender.tab) return false;"));
  assert.ok(focusMsg.includes("const onFrame = Boolean(at && (at.tagName === \"IFRAME\" || at.tagName === \"FRAME\"));"));
  const focusFn = background.slice(background.indexOf("async function focusedFrame"), background.indexOf("async function nameOnPage"));
  // Followed from the page's own cursor down through frames inside frames…
  assert.ok(focusFn.includes("if (a && a.on_frame) {") && focusFn.includes("want = a.frame_src;"));
  // Two frames at the same address: only the one with focus, else no answer.
  const one = new Function("asked", `${focusFn.slice(focusFn.indexOf("const one ="), focusFn.indexOf("const bySrc"))}; return one;`);
  assert.equal(one([{ focused: false }, { focused: true }])([0, 1]), 1);
  assert.equal(one([{ focused: true }, { focused: true }])([0, 1]), -1);
  assert.equal(one([{ focused: false }, { focused: false }])([0, 1]), -1);
  const asked4 = [];
  asked4[4] = { focused: false };
  assert.equal(one(asked4)([4], true), 4);
  // …else only one frame that has focus with its cursor on a box, never a pick among several.
  assert.ok(focusFn.includes("a && a.focused === true && a.on_frame !== true") && focusFn.includes("focused.length === 1"));
  assert.ok(background.includes("await focusedFrame(tabId, out.frame_src)") && background.includes("await focusedFrame(tabId, top.frame_src)"));
  assert.ok(background.includes("if (focus == null) return { ok: false, error: \"The cursor is in an embedded part of the page: click the box first, then press the key.\" };"));
  // A capture that came too late is never kept for a click on it.
  assert.ok(background.includes("if (cut.on) return null;") && background.includes("if (!shot) cut.on = true;"));
  // Another site's frame gives only a little text.
  assert.ok(background.includes("own ? MAX_FRAME_TEXT : MAX_OTHER_FRAME_TEXT"));
  // A held key for a box in a frame is named, and checked after the OK, in that frame.
  const naming = background.slice(background.indexOf("async function nameOnPage"), background.indexOf("// A page that loads anew"));
  assert.ok(naming.includes('if (action === "key" && top && top.in_frame)') && naming.includes("await focusedFrame(tabId, top.frame_src)"));
  assert.ok(background.includes('sendToFrame(tab.id, frame.frameId, { type: "act", action: "fill"'));
  // The person's sign-in goes only to the page's own site's frames, never a
  // widget another site put on the page: listed, checked and filled.
  const fieldsFn = background.slice(background.indexOf("async function pageFields"), background.indexOf("async function pageHasSignIn"));
  assert.ok(fieldsFn.includes(".filter((frame) => tab && sameOwner(frame.url, tab.url))"));
  // Each frame numbers in its own block, past the page's own numbers, so a
  // box the page numbers later is never taken for a frame's.
  assert.ok(background.includes("const bases = frames.map((frame) => slotFor(state, frame) * FRAME_BLOCK);"));
  assert.ok(background.includes("if (!Number.isFinite(n) || n <= FRAME_BLOCK) return null;"));
  // Kept in session storage: the worker may stop between the form and the fill.
  assert.ok(background.includes("await chrome.storage.session.set({ [frameKey(tabId)]: state });"), "one key per tab");
  assert.ok(!/const frame(Refs|Focus) = new Map\(\)/.test(background));
  // Blocks are handed out under the tab's lock: two steps at once never give one frame two.
  assert.ok(background.includes("const prev = frameLocks.get(tabId) || Promise.resolve();"));
  assert.equal((background.match(/await blocksFor\(tabId, frames\)/g) || []).length, 2);
  assert.equal((background.match(/slotFor\(state, frame\) \*/g) || []).length, 1, "blocks are handed out only under the lock");
  // A hand-over answered "didn't finish" puts up no bar.
  const hand = background.slice(background.indexOf("async function handOver"), background.indexOf("async function bringUp"));
  assert.ok(hand.indexOf("if (late.on) return") > 0 && hand.indexOf("if (late.on) return") < hand.indexOf("saveHandovers(all)"));
  // Frames are read all at once, within one deadline each, not one after another.
  assert.equal((background.match(/const got = await Promise.all\(/g) || []).length, 3, "frames are asked all at once");
  const formFn = background.slice(background.indexOf("async function handoverForm"), background.indexOf("async function finishHandover"));
  assert.ok(formFn.indexOf("!sameOwner(frame.url, tab.url)") > 0 && formFn.indexOf("!sameOwner(frame.url, tab.url)") < formFn.indexOf("sendToFrame("));
  const psl = readFileSync(new URL("../../extension/psl.js", import.meta.url), "utf8");
  const siteBox = { globalThis: {} };
  siteBox.globalThis = siteBox;
  vm.runInNewContext(`${psl}; ${background.slice(background.indexOf("const PSL = "), background.indexOf("/** Whether a frame is"))}; globalThis.siteOf = siteOf;`, siteBox);
  const { siteOf } = siteBox;
  // Where anyone gets a subdomain, each subdomain is its own owner.
  assert.notEqual(siteOf("myapp.github.io"), siteOf("attacker.github.io"));
  assert.notEqual(siteOf("a.vercel.app"), siteOf("b.vercel.app"));
  assert.notEqual(siteOf("x.s3.amazonaws.com"), siteOf("y.s3.amazonaws.com"));
  assert.equal(siteOf("login.myapp.github.io"), siteOf("myapp.github.io"));
  assert.equal(siteOf("github.io"), "");
  // An address is only ever the very same address.
  assert.notEqual(siteOf("192.168.0.5"), siteOf("10.20.0.5"));
  assert.equal(siteOf("10.20.0.5"), "10.20.0.5");
  assert.notEqual(siteOf("a.wpenginepowered.com"), siteOf("b.wpenginepowered.com"));
  assert.notEqual(siteOf("victim.me.uk"), siteOf("evil.me.uk"));
  assert.notEqual(siteOf("trust-a.nhs.uk"), siteOf("trust-b.nhs.uk"));
  assert.notEqual(siteOf("x.gob.mx"), siteOf("y.gob.mx"));
  assert.notEqual(siteOf("a.hf.space"), siteOf("b.hf.space"));
  assert.notEqual(siteOf("victim.uk.com"), siteOf("evil.uk.com"));
  assert.equal(siteOf("www.example.com"), siteOf("login.example.com"));
  assert.equal(siteOf("disneyworld.disney.go.com"), siteOf("cdn.registerdisney.go.com"));
  assert.equal(siteOf("shop.example.co.uk"), "example.co.uk");
  assert.notEqual(siteOf("a.co.uk"), siteOf("b.co.uk"));
  assert.notEqual(siteOf("shop.example.com"), siteOf("widget.example.net"));
  // The whole Public Suffix List, not a guess: long country endings,
  // wildcards and their exceptions.
  assert.notEqual(siteOf("a.school.nz"), siteOf("b.school.nz"));
  assert.notEqual(siteOf("a.tokyo.jp"), siteOf("b.tokyo.jp"));
  assert.equal(siteOf("www.city.kawasaki.jp"), "city.kawasaki.jp");
  assert.equal(siteOf("x.y.ck"), "x.y.ck");
  assert.equal(siteOf("a.www.ck"), "www.ck");
  assert.equal(siteOf("shop.example.com.au"), "example.com.au");
  assert.equal(siteOf("bücher.example.de"), "example.de");
  assert.equal(siteOf("login.shop.localhost"), "shop.localhost");
  // Injected now, not once a page that keeps loading is idle.
  assert.ok(!/executeScript\(\{ target: \{ tabId \}, files: PAGE_FILES \}\)/.test(background));
});

test("a screenshot blacks out a frame whose page shows a password, card or code box", () => {
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const psl = readFileSync(new URL("../../extension/psl.js", import.meta.url), "utf8");
  const box = { URL };
  box.globalThis = box;
  vm.createContext(box);
  vm.runInContext(rules, box);
  vm.runInContext(src, box);
  vm.runInContext(psl, box);
  vm.runInContext("const OE = globalThis.OE;", box);
  vm.runInContext(`${background.slice(background.indexOf("function hostOf("), background.indexOf("/** Whether a frame is"))}; globalThis.siteOf = siteOf;`, box);
  vm.runInContext(`${background.slice(background.indexOf("function frameMasks("), background.indexOf("async function screenshot("))}; globalThis.frameMasks = frameMasks;`, box);
  const plain = (masks) => JSON.parse(JSON.stringify(masks));
  const login = { x: 10, y: 10, w: 300, h: 200, src: "https://login.shop.example/sign-in" };
  const ad = { x: 400, y: 10, w: 300, h: 250, src: "https://ads.other.example/banner" };
  const code = { type: "text", autocomplete: "one-time-code", name: "code", id: "", ariaLabel: "", placeholder: "", label: "" };
  const email = { type: "email", autocomplete: "username", name: "email", id: "", ariaLabel: "", placeholder: "", label: "" };
  const frame = (url, fields, more = false) => ({ frameId: 3, result: { url, fields, more } });
  // The code box's frame goes black, the advert beside it doesn't.
  assert.deepEqual(plain(box.frameMasks([frame("https://login.shop.example/sign-in?step=2", [code])], [login, ad])), [
    { x: 10, y: 10, w: 300, h: 200 },
  ]);
  // Nothing secret on screen in any frame: nothing extra blacked out.
  assert.deepEqual(plain(box.frameMasks([frame("https://login.shop.example/sign-in", [email])], [login, ad])), []);
  // A secret box in a frame no frame on screen is matched to (a frame
  // inside a frame), or with no address: every frame goes black.
  const all = plain(box.frameMasks([frame("https://inner.third.example/x", [code])], [login, ad]));
  assert.equal(all.length, 2);
  assert.equal(plain(box.frameMasks([frame("about:blank", [code])], [login, ad])).length, 2);
  // A secret box in a frame inside a frame, even of a listed frame's site:
  // every frame goes black.
  const nested = { frameId: 4, result: { url: "https://login.shop.example/code", fields: [code], more: false, nested: true } };
  assert.equal(plain(box.frameMasks([frame("https://login.shop.example/sign-in", [email]), nested], [login, ad])).length, 2);
  // Too many boxes to tell: treated as secret.
  assert.equal(plain(box.frameMasks([frame("https://login.shop.example/a", [], true)], [login, ad])).length, 1);
  // The screenshot waits for the frames' word, and none means no picture.
  const shot = background.slice(background.indexOf("async function screenshot("), background.indexOf("async function screenshot(") + 2000);
  assert.ok(shot.includes("if (!frames) return null;"));
  assert.ok(shot.indexOf("if (!frames) return null;") < shot.indexOf("captureVisibleTab"));
  assert.ok(shot.includes("OE.scaledMasks(masks,"));
});

test("a frame on an email or chat site, a connected Open Executive or titled as card fields is never read or acted on", () => {
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const box = { URL };
  box.globalThis = box;
  vm.createContext(box);
  vm.runInContext(rules, box);
  vm.runInContext(src, box);
  vm.runInContext(`const OE = globalThis.OE; ${background.slice(background.indexOf("function readableFrame("), background.indexOf("/** The page's frames worth reading"))}; globalThis.readableFrame = readableFrame;`, box);
  const origins = ["https://exec.example.com"];
  assert.equal(box.readableFrame("https://login.shop.example/sign-in", origins), true);
  // A comments box that posts as the person.
  assert.equal(box.readableFrame("https://www.facebook.com/plugins/comments.php", origins), false);
  assert.equal(box.readableFrame("https://acme.slack.com/embed", origins), false);
  // Another Open Executive the page frames: its cards are never pressed.
  assert.equal(box.readableFrame("https://exec.example.com/chat", origins), false);
  assert.equal(box.readableFrame("https://js.stripe.com/v3/elements", origins), false);
  assert.equal(box.readableFrame("about:blank", origins), false);
  // The list skips them, and a frame the page titles as card fields.
  const frames = background.slice(background.indexOf("async function pageFrames("), background.indexOf("/** Where a frame's page is now"));
  assert.ok(frames.includes("!readableFrame(v.url, origins)"));
  assert.ok(frames.includes("OE.paymentFrame(el.src, el.title || el.name)") && frames.includes("cardHosts.has(new URL(v.url).host)"));
  // A step on a numbered frame checks where that frame is now, not where it was.
  const act = background.slice(background.indexOf("async function actOnPage("), background.indexOf("/** The frame the cursor is really in"));
  assert.equal((act.match(/!readableFrame\(await frameUrl\(tabId, /g) || []).length, 2);
  assert.ok(act.indexOf("!readableFrame(await frameUrl(tabId, frame.frameId)") < act.indexOf("sendToFrame(tabId, frame.frameId"));
});

test("the page's own sign-in frame is read even behind six adverts", async () => {
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const psl = readFileSync(new URL("../../extension/psl.js", import.meta.url), "utf8");
  const results = [{ frameId: 0, result: { url: "https://www.shop.example/plans", w: 1200, h: 900, cardHosts: [] } }];
  for (let i = 1; i <= 7; i++) results.push({ frameId: i, result: { url: `https://ads${i}.other.example/slot`, w: 300, h: 250, cardHosts: [] } });
  results.push({ frameId: 9, result: { url: "https://login.shop.example/sign-in", w: 400, h: 500, cardHosts: [] } });
  const box = {
    URL,
    setTimeout,
    clearTimeout,
    chrome: { scripting: { executeScript: async () => results } },
  };
  box.globalThis = box;
  vm.createContext(box);
  vm.runInContext(rules, box);
  vm.runInContext(src, box);
  vm.runInContext(psl, box);
  const part = (from, to) => background.slice(background.indexOf(from), background.indexOf(to));
  vm.runInContext(
    [
      "const OE = globalThis.OE; const MAX_FRAMES = 6; const FRAME_MS = 1000; const connectedOrigins = async () => [];",
      part("function within(", "/** Whether a frame's page may be read"),
      part("function readableFrame(", "/** Where a frame's page is now"),
      part("function hostOf(", "/** The frame a number belongs to"),
      "globalThis.pageFrames = pageFrames;",
    ].join("\n"),
    box,
  );
  const frames = await box.pageFrames(1);
  assert.equal(frames.length, 6);
  assert.equal(frames[0].url, "https://login.shop.example/sign-in");
});

test("a key goes to a frame matched only by site only when that frame says it has the focus", () => {
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const fn = background.slice(background.indexOf("async function focusedFrame("), background.indexOf("async function nameOnPage") > 0 ? background.indexOf("async function nameOnPage") : undefined);
  assert.ok(fn.includes("if (exact.length) return one(exact, true);"));
  assert.ok(fn.includes("=== origin(want) ? i : -1)).filter((i) => i >= 0), false)"));
  const one = new Function("asked", `${fn.slice(fn.indexOf("const one ="), fn.indexOf("const bySrc"))}; return one;`);
  // One frame at the very address: it, if it answered.
  assert.equal(one([{ focused: false }])([0], true), 0);
  assert.equal(one([null])([0], true), -1);
  // One frame of the same site only: it must say it has the focus.
  assert.equal(one([{ focused: false }])([0], false), -1);
  assert.equal(one([{ focused: true }])([0], false), 0);
});

test("a Choose an account page: its rows, each one account, and Use another account", () => {
  assert.equal(OE.accountChooserPage(["Sign in - Google Accounts", "Choose an account"]), true);
  assert.equal(OE.accountChooserPage(["Pick an account"]), true);
  assert.equal(OE.accountChooserPage(["Which account do you want to use?"]), true);
  assert.equal(OE.accountChooserPage(["Sign in", "Create an account"]), false);
  const row = OE.accountRow("Dana Reyes\nDana@HarborLinens.example\nSigned out");
  assert.equal(row.email, "dana@harborlinens.example");
  assert.equal(row.name, "Dana Reyes");
  // Signed out first, no name: just the email.
  assert.deepEqual({ ...OE.accountRow("Signed out\nsam@mail.example") }, { email: "sam@mail.example", name: "" });
  // Two accounts in one element is the list, not a row; no email is no row.
  assert.equal(OE.accountRow("Dana\ndana@a.example\nSam\nsam@b.example"), null);
  assert.equal(OE.accountRow("Use another account"), null);
  assert.equal(OE.accountRow("x".repeat(250) + " a@b.example"), null);
  assert.equal(OE.otherAccountLabel("Use another account"), true);
  assert.equal(OE.otherAccountLabel(" Add account "), true);
  assert.equal(OE.otherAccountLabel("Sign in with a different account"), true);
  assert.equal(OE.otherAccountLabel("Create account"), false);
  assert.equal(OE.otherAccountLabel("Remove an account"), false);
});

test("only the person's chat form picks an account, never the Executive's steps", () => {
  const background = readFileSync(new URL("../../extension/background.js", import.meta.url), "utf8");
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  assert.ok(background.includes('if (action === "fill" || action === "pick") return { ok: false, error: "Unknown step." };'));
  assert.ok(background.includes('action === "signin_pick"'), "the form's pick goes through handoverForm");
  assert.ok(content.includes('if (action === "pick") return pickAccount(args);'));
});

test("a Choose an account page counts as a sign-in step, so leaving it for the site finishes the hand-over", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  const has = content.slice(content.indexOf("function hasSignIn"), content.indexOf("let handBar"));
  assert.ok(has.includes("return TOP && accountChoices().accounts.length > 0;"), "a page with accounts to pick is a sign-in page");
  // The page itself is never "past" the sign-in; a page after it with no form is.
  const start = "https://accounts.google.com/v3/signin/accountchooser?continue=x";
  assert.equal(OE.pastSignIn(start, start, true), false);
  assert.equal(OE.pastSignIn(start, "https://accounts.google.com/v3/signin/challenge/pwd", true), false);
  assert.equal(OE.pastSignIn(start, "https://shop.example.com/account", false), true);
});

test("a time, a date or a number is turned into what a plain field takes", () => {
  assert.equal(OE.minutesOfDay("5:00 PM"), 17 * 60);
  assert.equal(OE.minutesOfDay("5 pm"), 17 * 60);
  assert.equal(OE.minutesOfDay("12:30 a.m."), 30);
  assert.equal(OE.minutesOfDay("17:15"), 17 * 60 + 15);
  assert.equal(OE.minutesOfDay("noon"), 12 * 60);
  assert.equal(OE.minutesOfDay("17"), null);
  assert.equal(OE.minutesOfDay("13 pm"), null);
  // A time slider that runs over a day's hours (6 to 24) takes hours.
  assert.equal(OE.fieldValue("range", "5:00 PM", { min: "6", max: "24" }), "17");
  assert.equal(OE.fieldValue("range", "5:30 PM", { min: "6", max: "24" }), "17.5");
  assert.equal(OE.fieldValue("range", "17", { min: "6", max: "24" }), "17");
  // Midnight on a slider that runs to 24 is its top end.
  assert.equal(OE.fieldValue("range", "midnight", { min: "6", max: "24" }), "24");
  assert.equal(OE.fieldValue("range", "12:00 AM", { min: "6", max: "24" }), "24");
  assert.equal(OE.fieldValue("range", "midnight", { min: "0", max: "23" }), "0");
  // Not a day's hours: a time means nothing to it.
  assert.equal(OE.fieldValue("range", "5:00 PM", { min: "0", max: "100" }), null);
  assert.equal(OE.fieldValue("range", "9 am", { min: "0", max: "10" }), null);
  assert.equal(OE.fieldValue("number", "six", {}), null);
  assert.equal(OE.fieldValue("time", "5:00 PM"), "17:00");
  assert.equal(OE.fieldValue("date", "Wednesday, December 9, 2026"), "2026-12-09");
  assert.equal(OE.fieldValue("date", "Dec 9th", { year: 2026 }), "2026-12-09");
  // No year, and long gone this year: next year's ("Jan 5" asked in December).
  const dec5 = new Date(2026, 11, 5);
  assert.equal(OE.fieldValue("date", "Jan 5", { today: dec5 }), "2027-01-05");
  assert.equal(OE.fieldValue("date", "Nov 20", { today: dec5 }), "2026-11-20");
  assert.equal(OE.fieldValue("date", "1/15", { today: dec5 }), "2027-01-15");
  assert.equal(OE.fieldValue("date", "1/15/26", { today: dec5 }), "2026-01-15");
  assert.equal(OE.fieldValue("date", "January 5, 2026", { today: dec5 }), "2026-01-05");
  assert.equal(OE.fieldValue("datetime-local", "Jan 5 at 7 pm", { today: dec5 }), "2027-01-05T19:00");
  assert.equal(OE.fieldValue("date", "12/9/2026"), "2026-12-09");
  assert.equal(OE.fieldValue("date", "2026-12-09"), "2026-12-09");
  assert.equal(OE.fieldValue("month", "December 2026"), "2026-12");
  assert.equal(OE.fieldValue("month", "Dec 2026"), "2026-12");
  assert.equal(OE.fieldValue("month", "soon"), null);
  assert.equal(OE.fieldValue("month", "2026-12"), "2026-12");
  assert.equal(OE.fieldValue("datetime-local", "December 9, 2026 at 5:30 PM"), "2026-12-09T17:30");
  assert.equal(OE.fieldValue("date", "next week"), null);
});

test("a custom slider is moved the right way until it reads the value", () => {
  assert.equal(OE.stepToward({ number: "6", text: "6:00 AM" }, "5:00 PM"), 1);
  assert.equal(OE.stepToward({ number: "20", text: "8:00 PM" }, "5:00 PM"), -1);
  assert.equal(OE.stepToward({ number: "17", text: "5:00 PM" }, "5:00 pm"), 0);
  assert.equal(OE.stepToward({ number: "3", text: "" }, "6"), 1);
  assert.equal(OE.stepToward({ number: "6", text: "" }, "6"), 0);
  assert.equal(OE.stepToward({ number: null, text: "Dec 9, 2026" }, "December 12, 2026"), 1);
  // A year on one side only: the other's year, so it moves forward.
  assert.equal(OE.stepToward({ number: null, text: "Dec 9, 2026" }, "December 12"), 1);
  assert.equal(OE.stepToward({ number: null, text: "Dec 9" }, "December 7, 2026"), -1);
  // What it shows comes first: a number behind "5:00 PM" may be minutes.
  assert.equal(OE.stepToward({ number: "360", text: "6:00 AM" }, "17"), 1);
  assert.equal(OE.stepToward({ number: "1080", text: "6:00 PM" }, "5:00 PM"), -1);
  // Nothing to compare: it says so rather than guessing a way.
  assert.equal(OE.stepToward({ number: null, text: "Medium" }, "Large"), null);
  // A number shown with a unit: its own number, the same unit.
  assert.equal(OE.stepToward({ number: "50", text: "$50" }, "80"), 1);
  assert.equal(OE.stepToward({ number: "50", text: "$50" }, "$40"), -1);
  assert.equal(OE.stepToward({ number: "1000", text: "$1,000" }, "$1,000"), 0);
  // Out of a whole: its first number is the slider's own.
  assert.equal(OE.stepToward({ number: "3", text: "3 of 10" }, "5"), 1);
  assert.equal(OE.stepToward({ number: "2", text: "Step 2 of 5" }, "1"), -1);
  assert.equal(OE.stepToward({ number: "7", text: "3 of 10" }, "5"), null);
  // A fraction is not a date when a number is asked.
  assert.equal(OE.stepToward({ number: "3", text: "3/10" }, "5"), 1);
  assert.equal(OE.stepToward({ number: "2", text: "2/5" }, "4"), 1);
  // One unit, singular or plural.
  assert.equal(OE.stepToward({ number: "1", text: "1 guest" }, "2 guests"), 1);
  assert.equal(OE.stepToward({ number: "3", text: "3 guests" }, "1 guest"), -1);
  assert.equal(OE.stepToward({ number: "5", text: "Day 5" }, "December 30"), null);
  // Across a new year, "December 30" is the one just before Jan 2, 2027.
  assert.equal(OE.stepToward({ number: null, text: "Jan 2, 2027" }, "December 30"), -1);
  assert.equal(OE.stepToward({ number: null, text: "December 30" }, "Jan 2, 2027"), 1);
  assert.equal(OE.stepToward({ number: null, text: "Sat, Dec 26" }, "Jan 2"), 1);
  assert.equal(OE.stepToward({ number: null, text: "Jan 2" }, "Dec 30"), -1);
  assert.equal(OE.stepToward({ number: null, text: "Dec 9" }, "Dec 12"), 1);
  // Midnight past an evening is the day's end, not its start.
  assert.equal(OE.stepToward({ number: "1380", text: "11:00 PM" }, "midnight"), 1);
  assert.equal(OE.stepToward({ number: "1440", text: "12:00 AM" }, "11:00 PM"), -1);
  assert.equal(OE.stepToward({ number: "1440", text: "12:00 AM" }, "midnight"), 0);
  assert.equal(OE.stepToward({ number: "0", text: "12:00 AM" }, "6:00 AM"), 1);
  // With its min and max known, only its max is the day's end (a number from 1 or a timestamp isn't).
  assert.equal(OE.stepToward({ number: "1", text: "12:00 AM", min: "1", max: "96" }, "1:00 AM"), 1);
  assert.equal(OE.stepToward({ number: "96", text: "12:00 AM", min: "1", max: "96" }, "11:00 PM"), -1);
  assert.equal(OE.stepToward({ number: "480", text: "8:00 AM", min: "360", max: "1440" }, "midnight"), 1);
  assert.equal(OE.stepToward({ number: "480", text: "8:00 AM", min: "0", max: "1439" }, "midnight"), -1);
  // A word that only starts like a month isn't one.
  assert.equal(OE.stepToward({ number: "1", text: "1 - Novice" }, "3"), 1);
  assert.equal(OE.stepToward({ number: "2", text: "Decaf 2" }, "3"), 1);
  assert.equal(OE.stepToward({ number: null, text: "Sept 9, 2026" }, "Dec. 9, 2026"), 1);
  // A slot slider showing a date and a time: both count.
  assert.equal(OE.stepToward({ number: "100", text: "Wed, Dec 9, 5:00 PM" }, "Wed, Dec 9, 7:00 PM"), 1);
  assert.equal(OE.stepToward({ number: "100", text: "Wed, Dec 9, 7:00 PM" }, "Dec 9 7:00 PM"), 0);
  assert.equal(OE.stepToward({ number: "100", text: "Wed, Dec 9, 5:00 PM" }, "Dec 8, 9:00 PM"), -1);
  assert.equal(OE.stepToward({ number: "100", text: "Wed, Dec 9, 5:00 PM" }, "December 10"), 1);
  assert.equal(OE.stepToward({ number: "100", text: "Wed, Dec 9, 5:00 PM" }, "December 9"), 0);
  assert.equal(OE.stepToward({ number: null, text: "Wed, Dec 9" }, "December 9, 7:00 PM"), null);
});

test("a plain field's value is checked against its min and max", () => {
  // A month field given only a month, or a month already gone this year.
  const dec5 = new Date(2026, 11, 5);
  assert.equal(OE.fieldValue("month", "December", { today: dec5 }), "2026-12");
  assert.equal(OE.fieldValue("month", "Jan 5", { today: dec5 }), "2027-01");
  assert.equal(OE.fieldValue("month", "January 2026", { today: dec5 }), "2026-01");
  assert.equal(OE.fieldValue("month", "Decaf", { today: dec5 }), null);
  // A min or max written with seconds: a value on it is inside.
  assert.equal(OE.nativeSetValue("time", "9:00 AM", { min: "09:00:00", max: "17:00:00" }).value, "09:00");
  assert.ok(OE.nativeSetValue("time", "8:59 AM", { min: "09:00:00", max: "17:00:00" }).error);
  assert.equal(OE.nativeSetValue("datetime-local", "Dec 9, 2026 5:00 PM", { max: "2026-12-09T17:00:00" }).value, "2026-12-09T17:00");
  assert.equal(OE.nativeSetValue("range", "5:00 PM", { min: "6", max: "24" }).value, "17");
  assert.match(OE.nativeSetValue("range", "30", { min: "6", max: "24" }).error, /from 6 to 24/);
  assert.match(OE.nativeSetValue("number", "-1", { min: "0" }).error, /from 0 to any/);
  assert.match(OE.nativeSetValue("date", "2027-03-01", { min: "2026-12-01", max: "2027-02-28" }).error, /outside/);
  assert.equal(OE.nativeSetValue("date", "2027-01-15", { min: "2026-12-01", max: "2027-02-28" }).value, "2027-01-15");
  assert.match(OE.nativeSetValue("time", "5:00 AM", { min: "06:00", max: "23:00" }).error, /outside/);
  // A late-night range past midnight.
  assert.equal(OE.nativeSetValue("time", "11:00 PM", { min: "22:00", max: "02:00" }).value, "23:00");
  assert.equal(OE.nativeSetValue("time", "1:00 AM", { min: "22:00", max: "02:00" }).value, "01:00");
  assert.match(OE.nativeSetValue("time", "5:00 PM", { min: "22:00", max: "02:00" }).error, /outside/);
  assert.match(OE.nativeSetValue("number", "six", {}).error, /can't take/);
  // Snapped to its step, never a long decimal.
  const tenPast = OE.nativeSetValue("number", "5:10 PM", { min: "6", max: "24", step: "0.25" });
  assert.equal(tenPast.value, "17.25");
  assert.match(tenPast.note, /steps of 0.25/);
  assert.equal(OE.nativeSetValue("number", "5:10 PM", { min: "6", max: "24", step: "1" }).value, "17");
  // A number box with no step of its own takes the amount as asked.
  assert.equal(OE.nativeSetValue("number", "49.99", {}).value, "49.99");
  assert.equal(OE.nativeSetValue("range", "5:30 PM", { min: "6", max: "24", step: "0.5" }).note, undefined);
  assert.equal(OE.nativeSetValue("range", "17.3", { min: "6", max: "24", step: "any" }).value, "17.3");
  // Snapped to a step: within one step is landed, "any" means exactly.
  assert.equal(OE.landedOn("17", "17.5", null), true);
  assert.equal(OE.landedOn("17", "19", "1"), false);
  assert.equal(OE.landedOn("17.25", "17.25", "any"), true);
  assert.equal(OE.landedOn("17.25", "17", "any"), false);
});

test("the page sets sliders, dates and times through the shared helpers", () => {
  const content = readFileSync(new URL("../../extension/content.js", import.meta.url), "utf8");
  // A field that isn't a dropdown is set in one step.
  assert.ok(content.includes("if (el.tagName !== \"SELECT\") return setControl(el, String(args.option || \"\"));"));
  // A plain slider or number box is stepped as the key would; a number box on Up/Down only.
  assert.ok(content.includes('el.getAttribute("type").toLowerCase() === "range" || args.key === "ArrowUp" || args.key === "ArrowDown"'));
  // Right lowers a slider on a right-to-left page.
  assert.ok(content.includes("const moved = own ? el.value !== before : stepNative(el, rtl ? -arrow : arrow);"));
  // The page hears the key first; a key it cancels is its own to handle.
  assert.ok(content.includes("const own = !el.dispatchEvent(new KeyboardEvent(\"keydown\", opts));"));
  // A step that didn't move (step="any", or at its end) isn't answered as done.
  assert.ok(content.includes("if (el.value === was) return false;"));
  assert.ok(content.includes('getComputedStyle(el).direction === "rtl"'));
  // Plain fields: min/max and the snap check; custom sliders: the press loop.
  assert.ok(content.includes("OE.nativeSetValue(type, wanted,"));
  assert.ok(content.includes('OE.landedOn(value, el.value, el.getAttribute("step"))'));
  assert.ok(content.includes("await OE.pressToward({"));
  // A key's answer reads the slider after the page redraws.
  assert.ok(content.includes("return settle().then(() => {\n        const reads = readingOf(el);"));
  assert.ok(content.includes("if (!slider) return { now: { ok: true, done: true } };"));
  // A value the page refuses is put back.
  assert.ok(content.includes("setValue(el, before);"));
  assert.ok(!content.includes("but the page won't take it"));
  // A value the page marks as off its steps isn't answered as set.
  assert.ok(content.includes("el.validity.stepMismatch || el.validity.rangeUnderflow || el.validity.rangeOverflow"));
  // An hours slider whose text is just its number still takes a time.
  assert.ok(content.includes('shown && !/^-?\\d+(\\.\\d+)?$/.test(shown.trim()) ? null : OE.fieldValue("range", wanted, { min, max })'));
  assert.ok(content.includes('el.readOnly || el.getAttribute("aria-readonly") === "true"'));
  // What a slider reads goes through readingOf, which never reads a sensitive field.
  assert.ok(content.includes('if (!el || el === document.body || OE.sensitiveField(attrs(el))) return "";'));
  assert.ok(content.includes("const reads = readingOf(el);\n      if (reads) parts.push"));
});

// A made-up slider for pressToward: `up` is what each key does to its value.
function fakeSlider({ value, min = 0, max = 100, step = 1, keys = { ArrowUp: 1, ArrowDown: -1, ArrowRight: 1, ArrowLeft: -1 }, text = (v) => "" }) {
  const s = { value, presses: [] };
  s.read = () => ({ number: String(s.value), text: text(s.value) });
  s.press = (way, sideways) => {
    const key = sideways ? (way > 0 ? "ArrowRight" : "ArrowLeft") : way > 0 ? "ArrowUp" : "ArrowDown";
    s.presses.push(key);
    const by = keys[key] || 0;
    s.value = Math.min(max, Math.max(min, s.value + by * step));
  };
  return s;
}
const noWait = async () => {};

test("a custom slider is pressed until it reads the value", async () => {
  const s = fakeSlider({ value: 6, min: 6, max: 24, step: 0.25, text: (v) => `${Math.floor(v) % 12 || 12}:${String((v % 1) * 60).padStart(2, "0")} ${v >= 12 ? "PM" : "AM"}` });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "5:00 PM" });
  assert.deepEqual([r.ok, r.reads, r.presses], [true, "5:00 PM", 44]);
  assert.ok(s.presses.every((k) => k === "ArrowUp"));
});

test("a slider that steps past the value stops at the nearest step", async () => {
  const s = fakeSlider({ value: 0, step: 5 });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "12" });
  assert.equal(r.ok, true);
  assert.equal(r.reads, "15");
  assert.match(r.note, /one step past it \(the step before read "10"\)/);
});

test("a slider that takes only Right and Left gets them from its first press", async () => {
  const s = fakeSlider({ value: 2, keys: { ArrowRight: 1, ArrowLeft: -1 } });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "5" });
  assert.equal(r.ok, true);
  assert.equal(s.value, 5);
  assert.deepEqual(s.presses, ["ArrowUp", "ArrowRight", "ArrowRight", "ArrowRight"]);
});

test("a slider where Right lowers the value stops rather than running away", async () => {
  // Takes no Up/Down, and Right lowers it (a right-to-left page).
  const s = fakeSlider({ value: 2, keys: { ArrowRight: -1, ArrowLeft: 1 } });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "5" });
  assert.equal(r.ok, false);
  assert.match(r.error, /other way/);
  assert.equal(s.presses.length, 2);
});

test("a slider that doesn't move with keys says so", async () => {
  const s = fakeSlider({ value: 2, keys: {} });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "5" });
  assert.equal(r.ok, false);
  assert.match(r.error, /doesn't move with keys/);
});

test("a slider that reaches its end before the value says it stopped there", async () => {
  const s = fakeSlider({ value: 20, max: 22 });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "30" });
  assert.equal(r.ok, false);
  assert.match(r.error, /its end/);
  assert.equal(s.value, 22);
});

test("a slider already at its end says so on the first press", async () => {
  const s = fakeSlider({ value: 10, max: 10 });
  const read = () => ({ ...s.read(), min: "0", max: "10" });
  const r = await OE.pressToward({ read, press: s.press, settle: noWait, wanted: "12" });
  assert.equal(r.ok, false);
  assert.match(r.error, /its end/);
});

test("a slider stops pressing at its time and at its most presses", async () => {
  let t = 0;
  const s = fakeSlider({ value: 0, max: 1000 });
  const timed = await OE.pressToward({ read: s.read, press: s.press, settle: async () => { t += 10; }, wanted: "900", until: 50, clock: () => t });
  assert.equal(timed.ok, false);
  assert.match(timed.error, /for time/);
  // A settle that runs past the time stops it before the next press.
  let t2 = 0;
  const slow = fakeSlider({ value: 0, max: 1000 });
  const late = await OE.pressToward({ read: slow.read, press: slow.press, settle: async () => { t2 += 60; }, wanted: "900", until: 50, clock: () => t2 });
  assert.match(late.error, /for time/);
  assert.equal(slow.presses.length, 1);
  assert.ok(s.value < 10);
  const s2 = fakeSlider({ value: 0, max: 1000 });
  const capped = await OE.pressToward({ read: s2.read, press: s2.press, settle: noWait, wanted: "900", maxPresses: 20 });
  assert.equal(capped.ok, false);
  assert.match(capped.error, /after 20 steps/);
  assert.equal(s2.value, 20);
});

test("a slider that can't be compared with the value isn't pressed", async () => {
  const s = fakeSlider({ value: 1, text: () => "Medium" });
  const r = await OE.pressToward({ read: s.read, press: s.press, settle: noWait, wanted: "Large" });
  assert.equal(r.ok, false);
  assert.deepEqual(s.presses, []);
});
