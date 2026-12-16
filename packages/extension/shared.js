// Open Executive browser extension: rules the page script and the background
// share. Loaded after site-rules.js and before content.js on every page, and
// by background.js. Plain script (no modules): it sets globalThis.OE.

(function (root) {
  // The site lists (site-rules.js, loaded first) an operator can change.
  const RULES = root.OE_SITE_RULES && typeof root.OE_SITE_RULES === "object" ? root.OE_SITE_RULES : {};
  const list = (v) => (Array.isArray(v) ? v.filter((h) => typeof h === "string" && h).map((h) => h.toLowerCase()) : []);

  // The version of the steps it understands. The site says its own in
  // /browser/hello; when they differ, the popup asks for an update.
  const PROTOCOL = 1;

  // Fields it never types into: the person fills those themselves.
  const SENSITIVE_AUTOCOMPLETE = /\b(current-password|new-password|one-time-code|cc-number|cc-csc|cc-exp|cc-exp-month|cc-exp-year)\b/i;
  const SENSITIVE_NAME =
    /(passw|passcode|\bpass\b|\bpwd\b|card.?num|cc.?num|cardnumber|cvv|cvc|csc|security.?code|\bpin\b|ssn|social.?security|\botp\b|one.?time|verification.?code|2fa|mfa|iban|routing.?num|account.?num|api.?key|secret|token)/i;

  /** Whether a field (by its attributes) is a password, card or similar. */
  function sensitiveField(attrs) {
    const type = String(attrs.type || "").toLowerCase();
    if (type === "password") return true;
    if (SENSITIVE_AUTOCOMPLETE.test(String(attrs.autocomplete || ""))) return true;
    const names = [attrs.name, attrs.id, attrs.ariaLabel, attrs.placeholder, attrs.label].map((v) => String(v || "")).join(" ");
    if (SENSITIVE_NAME.test(names)) return true;
    // A bare "code" field is a sign-in code, unless it's a zip, promo or
    // similar code.
    return CODE_NAME.test(names) && !NOT_A_SECRET_CODE.test(names);
  }
  const CODE_NAME = /(^|[^a-z])(code|passcode|auth.?code)([^a-z]|$)/i;
  const NOT_A_SECRET_CODE = /(zip|postal|post.?code|promo|coupon|discount|voucher|gift|referral|country|area|dial|currency|tax|sort|swift|bic|product|item|sku|invite)/i;

  // Payment fields a shop shows in a frame from its payment provider: the
  // screenshot never shows them.
  const PAYMENT_FRAME_HOSTS = list(RULES.paymentFrameHosts);
  const PAYMENT_FRAME_TITLE = /(card|payment|cvc|cvv|security code|expir|secure .*input)/i;

  /** The page's mask boxes (CSS pixels) in the screenshot's pixels. */
  function scaledMasks(masks, scale) {
    const k = Number.isFinite(scale) && scale > 0 ? scale : 1;
    return (Array.isArray(masks) ? masks : [])
      .slice(0, 400)
      .map((m) => ({ x: Number(m && m.x), y: Number(m && m.y), w: Number(m && m.w), h: Number(m && m.h) }))
      .filter((m) => [m.x, m.y, m.w, m.h].every(Number.isFinite) && m.w > 0 && m.h > 0)
      .map((m) => ({ x: Math.floor(m.x * k), y: Math.floor(m.y * k), w: Math.ceil(m.w * k) + 1, h: Math.ceil(m.h * k) + 1 }));
  }

  /** Whether a frame (its address and title) holds payment fields. */
  function paymentFrame(src, title) {
    if (PAYMENT_FRAME_TITLE.test(String(title || ""))) return true;
    let host = "";
    try {
      host = new URL(String(src || "")).hostname.toLowerCase();
    } catch {
      return false;
    }
    return PAYMENT_FRAME_HOSTS.some((h) => host === h || host.endsWith(`.${h}`));
  }

  /** Pages it never acts on: the browser's own, the extension stores, files. */
  function blockedUrl(url) {
    let u;
    try {
      u = new URL(String(url || ""));
    } catch {
      return true;
    }
    if (u.protocol !== "http:" && u.protocol !== "https:") return true;
    const host = u.hostname.toLowerCase();
    if (host === "chrome.google.com" && u.pathname.startsWith("/webstore")) return true;
    if (host === "chromewebstore.google.com" || host === "microsoftedge.microsoft.com") return true;
    return false;
  }

  // Email and chat sites: clicking or typing there can send a message, so it
  // does only when the person's Approvals level lets the step go
  // (Hands-off, or their tap on its Approve card): the step then carries
  // ``send_ok``. Anything else stops and the step waits on that card.
  const SENDING_HOSTS = list(RULES.sendingHosts);
  const SENDING_PATHS = (Array.isArray(RULES.sendingPaths) ? RULES.sendingPaths : [])
    .filter((p) => Array.isArray(p) && typeof p[0] === "string" && typeof p[1] === "string")
    .map(([h, path]) => [h.toLowerCase(), path.toLowerCase()]);

  function hostIs(host, base) {
    return host === base || host.endsWith("." + base);
  }

  /** Whether `url` is an email or chat site, where it only reads. */
  function sendingSite(url) {
    let u;
    try {
      u = new URL(String(url || ""));
    } catch {
      return false;
    }
    const host = u.hostname.toLowerCase().replace(/\.+$/, "");
    if (SENDING_HOSTS.some((h) => hostIs(host, h))) return true;
    return SENDING_PATHS.some(([h, path]) => hostIs(host, h) && u.pathname.toLowerCase().startsWith(path));
  }

  /** Why a click or type on `url` can't go now, or null when it can: an
   * email or chat site needs the step's `send_ok`, and a step approved on a
   * card for one page (`at`), on any site, runs only while that page is
   * still open. */
  function sendingStop(url, args) {
    const a = args && typeof args === "object" ? args : {};
    if (typeof a.at === "string" && a.at && a.at !== String(url || "")) {
      return { ok: false, error: "The page changed since this was approved. Look again." };
    }
    if (!sendingSite(url)) return null;
    if (a.send_ok !== true) {
      return { ok: false, sending_site: true, url: String(url || "").slice(0, 2048), error: SENDING_WAITS };
    }
    return null;
  }
  const SENDING_WAITS = "That's an email or chat site: clicking or typing there waits for their OK.";

  /** An http(s) address it may open. */
  function openableUrl(url) {
    return typeof url === "string" && url.length <= 2048 && /^https?:\/\//i.test(url.trim()) && !blockedUrl(url.trim());
  }

  /** The origin of a site the person connected, or "" when it isn't one. */
  function originOf(url) {
    try {
      const u = new URL(String(url || ""));
      return u.protocol === "https:" || u.hostname === "localhost" ? u.origin : "";
    } catch {
      return "";
    }
  }

  /** The Open Executive sites set up for everyone using this browser by its
   * administrator (Chrome policy, `managed_schema.json`): a browser an Open
   * Executive server runs for someone is connected this way, with nobody to
   * press Connect. Only well-formed origins count; [] when none are set. */
  async function managedOrigins() {
    try {
      const { origins } = await chrome.storage.managed.get("origins");
      return Array.isArray(origins) ? origins.map((o) => originOf(o)).filter((o, i, all) => o && all.indexOf(o) === i) : [];
    } catch {
      return [];
    }
  }

  /** The sites connected in the popup, then those set up by the browser's
   * administrator. */
  async function connectedOrigins() {
    let own = [];
    try {
      const { origins } = await chrome.storage.local.get("origins");
      own = Array.isArray(origins) ? origins : [];
    } catch {
      own = [];
    }
    const set = await managedOrigins();
    return [...own, ...set.filter((o) => !own.includes(o))];
  }

  /** Whether `url` is one of the connected Open Executive sites. */
  function onConnected(url, origins) {
    const origin = originOf(url);
    return origin !== "" && Array.isArray(origins) && origins.includes(origin);
  }

  /** Collapse whitespace and cut, for what a page says. */
  function squeeze(text, max) {
    const s = String(text || "").replace(/[ \t\f\v ]+/g, " ").replace(/\s*\n\s*/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
    return s.length > max ? s.slice(0, max) + "…" : s;
  }

  /** The option of a select whose text matches `wanted` (exact first, then contains). */
  function pickOption(options, wanted) {
    const w = String(wanted || "").trim().toLowerCase();
    if (!w) return -1;
    const texts = options.map((o) => String(o || "").trim().toLowerCase());
    const exact = texts.indexOf(w);
    if (exact >= 0) return exact;
    return texts.findIndex((t) => t.includes(w));
  }

  /** An Open Executive page's path ("/knowledge?tab=docs"), or "" when it isn't one. */
  function pagePath(path) {
    const p = typeof path === "string" ? path.trim() : "";
    const ok = p.length <= 512 && p.startsWith("/") && !p.startsWith("//") && !/[\\\s]/.test(p);
    // Pages only: never an API, sign-in or connector address (they download,
    // redirect or reload the tab).
    // No "." or ".." segment (or escaped dots and slashes) that could walk
    // it out to one of those.
    const bare = p.split(/[?#]/)[0];
    const walks = /(^|\/)\.{1,2}(\/|$)|%2e|%2f|%5c/i.test(bare);
    return ok && !walks && !/^\/(api|oauth|mcp|\.well-known)(\/|\?|#|$)/i.test(p) ? p : "";
  }

  /** The Open Executive tab (of this origin) the person is working in: the
   * one in front in the window they used last, else the one there they used
   * most recently, else the one they used most recently anywhere. Never one in the extension's own window, whichever tab took
   * the step. Tabs are chrome.tabs.Tab-shaped; null when there is none. */
  function workingTab(tabs, origin, { ownWindowId = null, focusedWindowId = null } = {}) {
    const mine = (tabs || []).filter(
      (t) => t && typeof t.id === "number" && t.windowId !== ownWindowId && originOf(t.url) === origin,
    );
    const inFront = mine.find((t) => t.active && t.windowId === focusedWindowId);
    if (inFront) return inFront;
    // In the window they are in first (lastAccessed is only there from Chrome 121).
    const here = mine.filter((t) => t.windowId === focusedWindowId);
    let best = null;
    for (const t of here.length ? here : mine) if (!best || (t.lastAccessed || 0) > (best.lastAccessed || 0)) best = t;
    return best;
  }

  // A sign-in form's fields: a password, a code from their phone, or the
  // account name a sign-in page asks for first.
  const SIGN_IN_AUTOCOMPLETE = /\b(current-password|new-password|one-time-code|username|webauthn)\b/i;

  /** Whether a field (by its attributes) belongs to a sign-in form. */
  function signInField(attrs) {
    const type = String(attrs.type || "").toLowerCase();
    if (type === "password") return true;
    if (SIGN_IN_AUTOCOMPLETE.test(String(attrs.autocomplete || ""))) return true;
    // A code from their phone or email, by its name or label.
    const names = [attrs.name, attrs.id, attrs.ariaLabel, attrs.placeholder, attrs.label].map((v) => String(v || "")).join(" ");
    return (CODE_NAME.test(names) && !NOT_A_SECRET_CODE.test(names)) || /(\botp\b|one.?time|verification.?code|2fa|mfa)/i.test(names);
  }

  // Fields that are never part of a sign-in, though a sign-in code's name
  // can look like theirs ("security code"): cards, bank and ID numbers, keys.
  const NOT_SIGN_IN_AUTOCOMPLETE = /\bcc-/i;
  const NOT_SIGN_IN_NAME =
    /(card|\bcc|cvv|cvc|csc|expir|ssn|social.?security|iban|routing|account.?num|tax|api.?key|secret)/i;
  // "Security code" is a card's, unless it is plainly a code they were sent.
  const CARD_SECURITY_CODE = /security.?code/i;
  const SENT_CODE = /(otp|one.?time|verif|sent|text|sms|email|2fa|mfa|authenticat)/i;

  /** A sign-in field's kind (by its attributes): password, code, email,
   * phone or text; null for a field no sign-in asks for (a card number, a
   * bank account, a key), which is never listed. */
  function signInFieldKind(attrs) {
    const type = String(attrs.type || "").toLowerCase();
    const autocomplete = String(attrs.autocomplete || "");
    const names = [attrs.name, attrs.id, attrs.ariaLabel, attrs.placeholder, attrs.label].map((v) => String(v || "")).join(" ");
    // First, even for a password box: a checkout often hides a CVV or PIN in one.
    if (NOT_SIGN_IN_AUTOCOMPLETE.test(autocomplete) || NOT_SIGN_IN_NAME.test(names)) return null;
    const sent = /\bone-time-code\b/i.test(autocomplete) || SENT_CODE.test(names);
    if (CARD_SECURITY_CODE.test(names) && !sent) return null;
    // A password box with "show password" on is a text box that keeps its autocomplete.
    if (type === "password" || /\b(current|new)-password\b/i.test(autocomplete)) return "password";
    if (/\bone-time-code\b/i.test(autocomplete) || /\bpin\b/i.test(names)) return "code";
    if (signInField(attrs) && !/\b(username|webauthn)\b/i.test(autocomplete) && type !== "email") return "code";
    if (type === "email" || /email/i.test(`${autocomplete} ${attrs.name || ""} ${attrs.id || ""}`)) return "email";
    if (type === "tel") return "phone";
    return "text";
  }

  /** Where a password or code outside any form has its sign-in fields: the
   * smallest box around it holding another listed field, climbing at most a
   * few levels and never to the page itself; else just its own box. Nodes
   * need only parentElement and contains. */
  function signInAreaOf(el, inputs, page, levels = 5) {
    const fields = Array.isArray(inputs) ? inputs : [];
    let box = composedParent(el);
    for (let depth = 0; box && box !== page && depth < levels; depth += 1) {
      const n = fields.filter((f) => composedContains(box, f)).length;
      if (n >= 2) return box;
      box = composedParent(box);
    }
    // Just its own box, never the page: a field right on the page stands alone.
    const own = composedParent(el);
    return own && own !== page ? own : el;
  }

  /** The element an element sits in, across a component's shadow root: a
   * page built of components (a sign-in box inside <faceplate-text-input>)
   * keeps its fields in the component, and the component in the page. */
  function composedParent(el) {
    if (!el) return null;
    if (el.parentElement) return el.parentElement;
    const up = el.parentNode;
    return up && up.host ? up.host : null;
  }

  /** Whether `box` holds `el`, inside components too. */
  function composedContains(box, el) {
    for (let x = el; x; x = composedParent(x)) if (x === box) return true;
    return false;
  }

  /** A component's inside, closed ones too where the browser lets the
   * extension see them. */
  function shadowOf(el) {
    const dom = typeof chrome !== "undefined" && chrome && chrome.dom;
    // Chrome takes only an HTML element here and throws on any other (an
    // SVG icon, MathML), which would fail the whole look: those have no
    // component inside the extension can read.
    if (dom && typeof dom.openOrClosedShadowRoot === "function" && typeof HTMLElement === "function" && el instanceof HTMLElement) {
      try {
        const any = dom.openOrClosedShadowRoot(el);
        if (any) return any;
      } catch {
        // Not one Chrome reads: its open inside, if any, below.
      }
    }
    return (el && el.shadowRoot) || null;
  }

  /** Every element under `root` that `match` keeps, in the order the page
   * shows them, inside components (shadow roots) too, at most `max`. A
   * component shows its own inside, with the page's elements it was given
   * where its slots are. */
  function deepFind(root, match, max = 2000) {
    const out = [];
    const visit = (el) => {
      if (out.length >= max) return;
      if (match(el)) out.push(el);
      if (el.tagName === "SLOT" && typeof el.assignedElements === "function") {
        const given = el.assignedElements({ flatten: true });
        if (given.length) {
          for (const g of given) visit(g);
          return;
        }
      }
      walk(shadowOf(el) || el);
    };
    const walk = (node) => {
      for (const child of Array.from(node.children || [])) {
        if (out.length >= max) return;
        visit(child);
      }
    };
    if (root) walk(root);
    return out;
  }

  /** The element the keyboard types into, inside components too (the page
   * itself names only the outermost component). */
  function deepActive(doc) {
    let el = doc ? doc.activeElement : null;
    for (let inside = el && shadowOf(el); inside && inside.activeElement; inside = shadowOf(el)) el = inside.activeElement;
    return el;
  }

  /** Whether a field is who you are, the first step of a sign-in: an email,
   * a phone number, or a box the page names a username. */
  // No password box yet (a sign-in that asks for the email first): the box
  // marked as the username if there is one (not a newsletter box above it),
  // else the first email, phone or username box. At most one.
  function signInAnchor(fields) {
    const steps = (fields || []).filter((f) => signInStep(f));
    const marked = steps.filter((f) => f.user === true);
    return (marked.length ? marked : steps).slice(0, 1);
  }

  // Whether a page's URL is on the site the person's sign-in form showed
  // (www. or not). A URL that can't be read, or no site, is never the same.
  function sameSite(url, site) {
    let host = "";
    try {
      host = new URL(String(url || "")).hostname.toLowerCase().replace(/^www\./, "");
    } catch {
      return false;
    }
    const want = String(site || "").toLowerCase().replace(/^www\./, "");
    return Boolean(want) && host === want;
  }

  // Whether an element the site drew anew since a look can be found again
  // by what it is (same name, role and link): only when it was the only one
  // like it at the look (`was.of`, null when the look didn't count them all)
  // and is the only one now. Look-alikes ("Add to cart" on each product) are
  // never told apart by place: a re-sorted list keeps the count and changes
  // which is which. Only on the page the look was taken on (`was.url`): an
  // app that moved to another view (a click that changed the route) may show
  // the same button for something else. 0 for the one found, -1 when it
  // can't be sure.
  function sameAgain(was, count, url) {
    return was && was.of === 1 && count === 1 && typeof was.url === "string" && was.url === url ? 0 : -1;
  }

  // The person's answers matched to the page's sign-in boxes now: each by
  // kind and label (its number first if that still fits), each box at most
  // once. All or none: if any answer no longer has its box (the page
  // changed), nothing is typed, so a sign-in is never sent half filled.
  // [{ ref, value }]
  function matchSignInFields(given, now, max) {
    const used = new Set();
    const out = [];
    for (const g of (given || []).slice(0, max)) {
      const value = g && typeof g.value === "string" ? g.value : "";
      if (!value || value.length > 300) return [];
      const same = (now || []).filter((f) => f.kind === g.kind && f.label === g.label && !used.has(f.ref));
      const field = same.find((f) => f.ref === g.ref) || same[0];
      if (!field) return [];
      used.add(field.ref);
      out.push({ ref: field.ref, value });
    }
    return out;
  }

  function signInStep(field) {
    return Boolean(field) && (field.kind === "email" || field.kind === "phone" || field.user === true);
  }

  /** A sign-in form's fields to ask for, in page order: past `max` every
   * password and code is kept, then the other fields nearest the first of
   * them. Without a password or code, only the first step of a sign-in that
   * asks who you are first (an email, a phone number or a username alone in
   * its form, the password on the next page); anything else, none. */
  function pickSignInFields(fields, max) {
    const all = Array.isArray(fields) ? fields : [];
    const secret = (f) => f.kind === "password" || f.kind === "code";
    const first = all.findIndex(secret);
    if (first < 0) return all.length === 1 && signInStep(all[0]) ? all.slice() : [];
    if (all.length <= max) return all.slice();
    const keep = new Set(all.filter(secret).slice(0, max));
    const others = all
      .map((f, i) => ({ f, i }))
      .filter((x) => !secret(x.f))
      // Nearest first; on a tie, the one before it (an email above a password).
      .sort((a, b) => Math.abs(a.i - first) - Math.abs(b.i - first) || a.i - b.i);
    for (const { f } of others) {
      if (keep.size >= max) break;
      keep.add(f);
    }
    return all.filter((f) => keep.has(f));
  }

  /** Whether a page handed over as a sign-in is now past it: a different
   * page (by address, not its #part) with no sign-in field left. */
  function pastSignIn(startUrl, nowUrl, nowHasSignIn) {
    if (nowHasSignIn) return false;
    try {
      const a = new URL(String(startUrl || ""));
      const b = new URL(String(nowUrl || ""));
      return a.origin + a.pathname + a.search !== b.origin + b.pathname + b.search;
    } catch {
      return false;
    }
  }

  // ---- A page that asks which account to sign in with ----
  // ("Choose an account", "Pick an account"): its rows, each one account
  // (a name and one email), shown in the chat's sign-in form to tap.

  const EMAIL_IN = /[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g;
  const CHOOSER = /\b(choose|pick|select)\s+(an|your|the)?\s*account\b|\bwhich account\b/i;
  // Lines in a row that say how the account is, not whose it is.
  const ROW_NOTE = /^(signed (in|out)|default|connected|disconnected|personal|work( or school)?( account)?|school|signed-out|logged (in|out)|currently signed in)\.?$/i;
  const OTHER_ACCOUNT = /^(use|add|choose|sign in with|log in with|sign in to|switch to)\s+(an?other|a different|a new|new)\s+account$|^(add|another|other) account$/i;

  /** Whether the page asks which account to use: its title or a heading
   * says so ("Choose an account", "Pick an account"). */
  function accountChooserPage(texts) {
    return (texts || []).some((t) => CHOOSER.test(String(t || "").slice(0, 200)));
  }

  /** One row of an account list: the one email in its text, and the line
   * that names whose it is (not the email, not "Signed out"). Null for text
   * with no email, more than one, or too much text to be one row. */
  function accountRow(text) {
    const all = String(text || "");
    if (!all.trim() || all.length > 240) return null;
    const emails = [...new Set((all.match(EMAIL_IN) || []).map((e) => e.toLowerCase()))];
    if (emails.length !== 1) return null;
    const email = emails[0];
    const name = all
      .split(/\n+/)
      .map((l) => l.replace(/\s+/g, " ").trim())
      .find((l) => l && !l.toLowerCase().includes(email) && !ROW_NOTE.test(l));
    return { email, name: name ? squeeze(name, 60) : "" };
  }

  /** The row that signs in with an account not on the list ("Use another account"). */
  function otherAccountLabel(text) {
    const t = String(text || "").replace(/\s+/g, " ").trim().replace(/[.…]+$/, "");
    return t.length <= 40 && OTHER_ACCOUNT.test(t);
  }

  // ---- Setting a slider, a date, a time or a number in one step ----
  //
  // A picker that moves 15 minutes per press took one step per press, and
  // the Executive guessed how many (Rufus, 12-05, a booking site's dinner
  // time slider). These turn the value it wants ("5:00 PM", "Dec 9") into
  // what the field itself takes.

  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  const MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];
  const pad = (n) => String(n).padStart(2, "0");

  /** A time of day as minutes past midnight ("5 pm", "5:30 PM", "17:00", "noon"), or null. */
  function minutesOfDay(text) {
    const t = String(text || "").trim().toLowerCase().replace(/\./g, "");
    if (t === "noon" || t === "midday") return 12 * 60;
    if (t === "midnight") return 0;
    const m = t.match(/^(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*(am|pm|a|p)?$/);
    if (!m) return null;
    let h = Number(m[1]);
    const min = m[2] ? Number(m[2]) : 0;
    if (min > 59) return null;
    if (m[3]) {
      if (h < 1 || h > 12) return null;
      h = (h % 12) + (m[3].startsWith("p") ? 12 : 0);
    } else if (!m[2] || h > 24) {
      return null;
    }
    return h === 24 && min === 0 ? 24 * 60 : h < 24 ? h * 60 + min : null;
  }

  /** A date as [year, month 1-12, day] ("2026-12-09", "12/9/2026", "Wednesday, December 9, 2026", "Dec 9"), or null. */
  function dateParts(text, thisYear) {
    const t = String(text || "").trim().toLowerCase().replace(/,/g, " ").replace(/(\d)(st|nd|rd|th)\b/g, "$1");
    let m = t.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    let y, mo, d;
    if (m) [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
    else if ((m = t.match(/^(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?$/))) {
      [mo, d, y] = [Number(m[1]), Number(m[2]), m[3] ? Number(m[3]) : thisYear];
      if (y < 100) y += 2000;
    } else {
      const words = t.split(/\s+/).filter(Boolean);
      // A whole month name or its short form ("dec", "sept", "december"),
      // never a word that only starts like one ("Novice", "Decaf").
      const monthOf = (w) => {
        const x = w.replace(/\.$/, "");
        const i = MONTHS.indexOf(x.slice(0, 3));
        return i >= 0 && (x.length === 3 || x === "sept" || MONTH_NAMES[i] === x) ? i + 1 : 0;
      };
      const mi = words.findIndex((w) => monthOf(w) > 0);
      if (mi < 0) return null;
      mo = monthOf(words[mi]);
      const nums = words.filter((w) => /^\d+$/.test(w)).map(Number);
      d = nums.find((n) => n >= 1 && n <= 31);
      y = nums.find((n) => n >= 1000) || thisYear;
      if (!d) return null;
    }
    if (!((y >= 1000 || y === thisYear) && mo >= 1 && mo <= 12 && d >= 1 && d <= 31)) return null;
    return [y, mo, d];
  }

  /**
   * The value to put in a plain field of this type for `wanted`, or null.
   * `range` and `number` take a number; a time of day is turned into hours
   * when the field runs over a day's hours (a time slider from 6 to 24).
   */
  function fieldValue(type, wanted, { min = null, max = null, year = null, today = new Date() } = {}) {
    year = year ?? today.getFullYear();
    const w = String(wanted || "").trim();
    if (!w) return null;
    if (type === "range" || type === "number") {
      if (/^-?\d+(\.\d+)?$/.test(w)) return w;
      const mins = minutesOfDay(w);
      const lo = min == null || min === "" ? null : Number(min);
      const hi = max == null || max === "" ? null : Number(max);
      // Only a slider of the day's hours (6 to 24, 0 to 23): at least half a day wide.
      if (mins != null && lo != null && hi != null && lo >= 0 && hi <= 24 && hi - lo >= 12) {
        // Midnight on a slider that runs to 24 is its top end, not its start.
        return String(mins === 0 && hi === 24 ? 24 : mins / 60);
      }
      return null;
    }
    if (type === "time") {
      const mins = minutesOfDay(w);
      return mins == null || mins >= 24 * 60 ? null : `${pad(Math.floor(mins / 60))}:${pad(mins % 60)}`;
    }
    if (type === "date" || type === "month") {
      let p = dateParts(w, year);
      // A month field given just a month ("December"): that month.
      if (!p && type === "month" && /^[a-z]+\.?$/i.test(w)) p = dateParts(`1 ${w}`, year);
      // No year given and more than a month gone: the next one ("Jan 5" in
      // December); for a month field, any month already past.
      if (p && !/\b\d{4}\b|\d\/\d{1,2}\/\d{2,4}$/.test(w)) {
        const asked = Date.UTC(p[0], p[1] - 1, p[2]);
        const now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
        const gone = type === "date" ? now - asked > 31 * 86400000 : p[0] * 12 + p[1] < today.getFullYear() * 12 + today.getMonth() + 1;
        if (gone) p = [p[0] + 1, p[1], p[2]];
      }
      if (!p) {
        if (type !== "month") return null;
        const mm = w.match(/^(\d{4})-(\d{1,2})$/);
        if (mm) return `${mm[1]}-${pad(mm[2])}`;
        // "December 2026", "Dec 2026"
        const named = dateParts(`${w.replace(/(\d{4})/, "1 $1")}`, year);
        return named ? `${named[0]}-${pad(named[1])}` : null;
      }
      return type === "date" ? `${p[0]}-${pad(p[1])}-${pad(p[2])}` : `${p[0]}-${pad(p[1])}`;
    }
    if (type === "datetime-local") {
      const at = w.match(/^(.*?)(?:\s+at\s+|\s+|T)(\d{1,2}(?::\d{2})?\s*(?:am|pm|a|p)?)$/i);
      if (!at) return null;
      const day = fieldValue("date", at[1], { year, today });
      const time = fieldValue("time", at[2]);
      return day && time ? `${day}T${time}` : null;
    }
    return null;
  }

  /**
   * Which way a slider must move to read `wanted`, from what it reads now:
   * 1 (up), -1 (down), 0 (there), or null when they can't be compared.
   * `now` is its number and its text ("17", "5:00 PM").
   */
  function stepToward(now, wanted) {
    const w = String(wanted || "").trim();
    const text = String(now.text || "").trim();
    if (text && text.toLowerCase().replace(/\s+/g, " ") === w.toLowerCase().replace(/\s+/g, " ")) return 0;
    const bare = /^-?\d+(\.\d+)?$/.test(w) ? Number(w) : null;
    // What it shows comes first: its number may be in another unit (minutes
    // behind a "5:00 PM").
    let tm = minutesOfDay(text);
    if (tm != null) {
      let wm = minutesOfDay(w) ?? (bare != null && bare >= 0 && bare <= 24 ? Math.round(bare * 60) : null);
      if (wm == null) return null;
      // Midnight past an evening is the day's end: a slider reading "12:00 AM"
      // with a number above its start, or midnight asked of one in the evening.
      // At its top: its number is its max (when the page gives one), else
      // above zero.
      const num = (v) => (v == null || v === "" ? null : Number(v));
      const nn0 = num(now.number);
      const top = num(now.max) != null ? nn0 != null && nn0 === num(now.max) && nn0 !== num(now.min) : nn0 != null && nn0 > 0;
      if (tm === 0 && top) tm = 24 * 60;
      // ...or of one that starts after midnight (a 6-to-24 slider).
      if (wm === 0 && (tm >= 12 * 60 || (num(now.min) ?? 0) > 0)) wm = 24 * 60;
      return Math.sign(wm - tm);
    }
    // A date with a time of day ("Wed, Dec 9, 5:00 PM"): the time apart.
    const TIME_IN = /\b(\d{1,2}(?::\d{2})\s*(?:am|pm|a\.m\.|p\.m\.)?|\d{1,2}\s*(?:am|pm|a\.m\.|p\.m\.))(?=\W*$|\s)/i;
    const split = (t) => {
      const m = t.match(TIME_IN);
      const mins = m ? minutesOfDay(m[1]) : null;
      return mins == null ? [t, null] : [t.replace(m[0], " "), mins];
    };
    const [textDay, textTime] = split(text);
    const [wantedDay, wantedTime] = split(w);
    // Dates only when both are dates: "3/10" next to "5" is three out of ten.
    const td = dateParts(textDay, 0);
    const wd = td ? dateParts(wantedDay, 0) : null;
    if (td && wd) {
      if (textTime != null || wantedTime != null) {
        const byDay = stepToward({ number: null, text: textDay.trim() }, wantedDay.trim());
        if (byDay !== 0) return byDay;
        // Same day: the times decide; a date asked without a time is already there.
        if (wantedTime == null) return 0;
        return textTime == null ? null : Math.sign(wantedTime - textTime);
      }
      const hasYear = (t) => /\b\d{4}\b/.test(t);
      const day = (p, y) => Date.UTC(y, p[1] - 1, p[2]);
      // A year on one side only: the year that puts the two closest
      // ("December 30" next to "Jan 2, 2027" is the December just before).
      const nearest = (p, other) => {
        const at = day(other, other[0]);
        return [other[0] - 1, other[0], other[0] + 1].map((y) => day(p, y)).sort((x, z) => Math.abs(x - at) - Math.abs(z - at))[0];
      };
      if (hasYear(w) && hasYear(text)) return Math.sign(day(wd, wd[0]) - day(td, td[0]));
      if (hasYear(text)) return Math.sign(nearest(wd, td) - day(td, td[0]));
      if (hasYear(w)) return Math.sign(day(wd, wd[0]) - nearest(td, wd));
      // No year either side: the nearest ("Jan 2" next to "Sat, Dec 26" is the January after).
      return Math.sign(nearest(wd, [2000, td[1], td[2]]) - day(td, 2000));
    }
    const nn = now.number == null || now.number === "" ? null : Number(now.number);
    // A number it shows as words ("Medium") can't be compared; one it shows
    // with a unit ("$50", "50 km") or out of a whole ("3 of 10") can, when its
    // first number is the slider's own.
    const shown = text.replace(/(\d),(\d{3})/g, "$1$2").match(/-?\d+(\.\d+)?/g);
    const sameNumber = !text || /^-?\d+(\.\d+)?$/.test(text) || (shown && Number(shown[0]) === nn);
    // "$60" next to "$50": the same words around one number.
    // "1 guest" and "2 guests" are one unit: a trailing plural "s" doesn't count.
    const unit = (t) => t.replace(/(\d),(\d{3})/g, "$1$2").replace(/-?\d+(\.\d+)?/, "#").replace(/\s+/g, "").toLowerCase().replace(/(?<=[a-z])s$/, "");
    const wn = w.replace(/(\d),(\d{3})/g, "$1$2").match(/-?\d+(\.\d+)?/g);
    const wantedNumber = bare ?? (wn && wn.length === 1 && text && unit(w) === unit(text) ? Number(wn[0]) : null);
    if (wantedNumber != null && nn != null && Number.isFinite(nn) && sameNumber) {
      return Math.sign(Number(wantedNumber) - nn);
    }
    return null;
  }

  /**
   * What to put in a plain slider, number, date or time field for `wanted`:
   * `{ value }`, or `{ error }` when it can't take it or it's outside the
   * field's min and max.
   */
  function nativeSetValue(type, wanted, { min = null, max = null, step = null, year = null, today = new Date() } = {}) {
    let value = fieldValue(type, wanted, { min, max, year, today });
    let note = "";
    // A number box with no step of its own isn't snapped here (the browser's default
    // step of 1 is the page's to check, and setControl puts back what it refuses); a slider always snaps.
    const stepped = type === "range" || (type === "number" && step != null && step !== "");
    if (value != null && stepped && step !== "any") {
      // The nearest value its step allows (5:10 PM on an hours box in
      // quarter hours is 17.25), never a long decimal it would refuse.
      const by = Number(step) > 0 ? Number(step) : 1;
      const base = min != null && min !== "" && Number.isFinite(Number(min)) ? Number(min) : 0;
      const snapped = String(Number((base + Math.round((Number(value) - base) / by) * by).toFixed(6)));
      if (Number(snapped) !== Number(value)) note = `It goes in steps of ${by}; this is the nearest to ${JSON.stringify(squeeze(wanted, 40))}.`;
      value = snapped;
    }
    const asked = JSON.stringify(squeeze(wanted, 40));
    if (value == null) {
      const range = min && max ? ` from ${min} to ${max}` : "";
      return { error: `That ${type} field can't take ${asked}. Give it a value it shows${range}.` };
    }
    const has = (v) => v !== null && v !== undefined && v !== "";
    // Numbers compare as numbers; dates and times as their written form,
    // which sorts the same way once a time has its seconds ("09:00" is "09:00:00").
    const full = (v) => String(v).replace(/(^|T)(\d{2}:\d{2})$/, "$1$2:00");
    const below = (a, b) => (type === "range" || type === "number" ? Number(a) < Number(b) : full(a) < full(b));
    // A time field whose max is before its min runs past midnight (22:00 to 02:00).
    const wraps = type === "time" && has(min) && has(max) && below(max, min);
    const outside = wraps
      ? below(value, min) && below(max, value)
      : (has(min) && below(value, min)) || (has(max) && below(max, value));
    if (outside) {
      return { error: `It goes from ${has(min) ? min : "any"} to ${has(max) ? max : "any"}; ${asked} is outside that.` };
    }
    return note ? { value, note } : { value };
  }

  /** Whether a slider set to `asked` landed on it, give or take one of its steps ("any": exactly). */
  function landedOn(asked, reads, step) {
    const s = step == null || step === "" ? 1 : Number(step);
    const within = Number.isFinite(s) && s > 0 ? s : 1e-9;
    return Math.abs(Number(reads) - Number(asked)) <= within;
  }

  /**
   * Presses a custom slider toward `wanted` until it reads it. `read()` gives
   * `{ number, text }`; `press(way, sideways)` presses once up (1) or down
   * (-1), with Up/Down keys or, `sideways`, Right/Left; `settle()` waits for
   * the page. Answers what the step answers: `{ ok, done, reads, presses }`,
   * or `{ ok: false, error }`.
   */
  async function pressToward({ read, press, settle, wanted, maxPresses = 300, until = Infinity, clock = Date.now }) {
    const shows = (r) => squeeze(r.text || (r.number == null ? "" : String(r.number)), 60);
    const key = (r) => `${r.number}|${r.text || ""}`;
    const asked = JSON.stringify(squeeze(wanted, 40));
    let last = null;
    let before = "";
    let sideways = false;
    for (let i = 0; i <= maxPresses; i += 1) {
      const now = read();
      const way = stepToward(now, wanted);
      const reads = shows(now);
      if (way === 0) return { ok: true, done: true, reads, presses: i };
      if (way == null) {
        return { ok: false, error: `It reads ${JSON.stringify(reads)}, which can't be compared with ${asked}. Give a value like the one it reads.` };
      }
      if (last != null && way !== last) {
        // Stepped past it: say so, and what the step before read.
        return { ok: true, done: true, reads, presses: i, note: `It doesn't stop exactly there; this is one step past it (the step before read ${JSON.stringify(before)}).` };
      }
      if (i === maxPresses) break;
      if (clock() > until) {
        return { ok: false, error: `It reads ${JSON.stringify(reads)} after ${i} steps and stopped there for time. Set it again to go on.` };
      }
      // Up and Down raise and lower a slider whichever way the page's text
      // runs (Right lowers one on a right-to-left page); a slider that takes
      // only Right and Left gets those from its first press on.
      const late = () => clock() > until;
      press(way, sideways);
      await settle();
      // A hidden page's timers can run a minute late: never press on past the time.
      if (late()) {
        return { ok: false, error: `It reads ${JSON.stringify(shows(read()))} after ${i + 1} steps and stopped there for time. Set it again to go on.` };
      }
      if (key(read()) === key(now) && i === 0 && !sideways) {
        sideways = true;
        press(way, true);
        await settle();
      }
      const after = read();
      const atEnd = (way > 0 ? now.max : now.min) != null && Number(now.number) === Number(way > 0 ? now.max : now.min);
      if (key(after) === key(now) && (i > 0 || atEnd)) {
        // It moved before and now won't: it's at its end.
        return { ok: false, error: `It stops at ${JSON.stringify(reads)}, its end; it doesn't go to ${asked}.` };
      }
      if (key(after) === key(now)) {
        return { ok: false, error: `It doesn't move with keys; it still reads ${JSON.stringify(reads)}. Drag or click on it instead (browser_click_at).` };
      }
      const moved = Number(after.number) - Number(now.number);
      if (now.number != null && now.number !== "" && Number.isFinite(moved) && Math.sign(moved) === -way) {
        return { ok: false, error: `It moves the other way with keys; it reads ${JSON.stringify(shows(after))}. Drag or click on it instead (browser_click_at).` };
      }
      last = way;
      before = reads;
    }
    return { ok: false, error: `It reads ${JSON.stringify(shows(read()))} after ${maxPresses} steps. Look again.` };
  }

  root.OE = { sensitiveField, paymentFrame, scaledMasks, signInField, signInFieldKind, signInAreaOf, composedParent, composedContains, shadowOf, deepFind, deepActive, sameSite, sameAgain, matchSignInFields, signInStep, signInAnchor, pickSignInFields, pastSignIn, accountChooserPage, accountRow, otherAccountLabel, sendingSite, sendingStop, blockedUrl, openableUrl, originOf, onConnected, managedOrigins, connectedOrigins, squeeze, pickOption, pagePath, workingTab, minutesOfDay, dateParts, fieldValue, stepToward, nativeSetValue, landedOn, pressToward, PROTOCOL };
})(globalThis);
