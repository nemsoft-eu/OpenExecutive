"""Generic web-page change-detection adapter.

Watches an arbitrary web page that publishes no feed — a competitor's pricing
page, a careers page, a leadership/about page, a terms-of-service page — and
emits a Signal when its visible text changes. This is the second half of the
"watch arbitrary things" capability (the `query` adapter covers searchable
developments; this covers a *specific page* you want to know changed).

How it works (STATEFUL — the first stateful adapter):
  1. Fetch the page (bounded, SSRF-guarded) and reduce it to normalized
     visible text (strip script/style, drop tags, unescape entities, collapse
     whitespace). This deliberately ignores markup/layout churn so only
     content changes register.
  2. Hash the normalized text.
  3. Compare to the last-seen hash in the `page_watch_state` table:
       - unseen (first poll)  → store baseline, emit NOTHING (no spurious alert)
       - unchanged            → emit nothing
       - changed              → emit ONE Signal with a short diff summary,
                                 then update the stored baseline.

Watchlist row shape:
  - ``signal_type``: ``"page_watch"``
  - ``target``: the page URL (public http/https).
  - ``config_json``: optional ``{"label": "Acme pricing"}``.
  - ``trigger_json``: optional ``{"keywords": [...]}`` — only surface a change
    when the added/changed text contains a keyword (same idea as rss).

Severity hint is LOW (arbitrary-page diffs are noisy); capture-time enrichment
scores relevance and the watchlist's severity_floor filters. Dedup key folds
slug + the new content hash, so a repeated identical change is idempotent even
if the state row is lost.
"""
from __future__ import annotations

import difflib
import hashlib
import logging
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import httpx

from openexecutive.alerts.models import AlertSeverity
from openexecutive.config import get_settings
from openexecutive.monitoring import store
from openexecutive.monitoring.models import (
    PAGE_WATCH_FETCH_KEY,
    PAGE_WATCH_FETCH_LEGACY_XCRAWL,
    SOURCE_KIND_PAGE_WATCH,
    TRIGGER_EVERY_CHANGE,
    Signal,
    WatchlistItem,
)
from openexecutive.monitoring.sources._http import (
    FetchOverflowError,
    fetch_bounded,
    validate_target_url,
)
from openexecutive.monitoring.sources.base import COULD_NOT_REACH, observe
from openexecutive.utils.html_tags import _DROP_BLOCK_TAGS, _WS_RE, visible_text

logger = logging.getLogger(__name__)

# Pages change slowly; 6h is polite and sufficient. Per-row cadence can tighten.
_DEFAULT_POLL_MINUTES = 360

# The legacy fetch marker (config_json["fetch"] == "xcrawl") lives in
# monitoring.models; see PAGE_WATCH_FETCH_KEY / PAGE_WATCH_FETCH_LEGACY_XCRAWL.

# Cap the text we SNAPSHOT (store) and DIFF — NOT what we hash. Detection
# hashes the full normalized text so a change anywhere on the page registers;
# the snapshot/diff are only for the human-readable summary, so bounding them
# keeps storage + difflib cost in check without creating a detection blind spot.
_MAX_TEXT_CHARS = 100_000
# Hard cap on words fed to difflib.SequenceMatcher (O(N·M), autojunk off) — a
# high-entropy page that mutates every poll otherwise burns CPU per tick.
_MAX_DIFF_WORDS = 8_000
# Bounds on the change summary written into the alert / persisted payload.
_SUMMARY_SNIPPET_CHARS = 160
_ADDED_TEXT_CHARS = 1_000
# Each side of a "was … now …" line, so the whole line fits a summary.
_CHANGE_SIDE_CHARS = 60
# Headline links: an anchor counts when its text reads like a title (at
# least this many words and characters), which leaves out menus, buttons
# and "Read more". Bounded per page and per change.
_HEADLINE_MIN_WORDS = 4
_HEADLINE_MIN_CHARS = 20
_HEADLINE_MAX_CHARS = 200
_MAX_LINKS_PER_PAGE = 300
_MAX_NEW_LINKS = 10
# Headlines sit near the top of a listing page; the link parse reads only
# this much of the body, on top of the full-text reduction.
_LINK_SCAN_BYTES = 512_000


class PageWatchSource:
    kind: str = SOURCE_KIND_PAGE_WATCH
    default_poll_interval_minutes: int = _DEFAULT_POLL_MINUTES
    # Keeps its own first-observation baseline in page_watch_state.
    seed_on_first_poll: bool = False

    async def poll(
        self, item: WatchlistItem, *, db_path: Path | None = None
    ) -> list[Signal]:
        if not item.target:
            logger.warning("page_watch: watchlist %r has empty target — skipping", item.slug)
            return []

        ok, reason = validate_target_url(item.target)
        if not ok:
            logger.warning("page_watch: rejecting %r target — %s", item.slug, reason)
            return []

        fetched = await self._fetch_httpx(item)
        if fetched is None:
            # Fetch failed (already logged at the fetch site) — drop this tick.
            observe(item, COULD_NOT_REACH)
            return []
        text, links = fetched
        if not text:
            # An empty extraction (e.g. a JS-only shell or a fetch that returned
            # no markup) is not a meaningful baseline — skip rather than store
            # an empty hash that would later "change" into real content.
            logger.debug("page_watch: %s produced no extractable text", item.slug)
            return []

        # Hash the FULL normalized text so a change anywhere on the page is
        # detected; only the snapshot we store + diff is length-capped.
        content_hash = hashlib.sha256(text.encode()).hexdigest()
        snapshot = text[:_MAX_TEXT_CHARS]
        prior = store.get_page_watch_state(item.slug, db_path=db_path)

        # A row still tagged with the legacy xcrawl marker has a baseline
        # captured as scraped markdown, which never hashes equal to the
        # httpx text of the same page. Re-capture it silently and clear the
        # marker so the switch of fetcher is not reported as a page change.
        # Only a stored row can have its marker cleared, so an unsaved item
        # (no id) is compared normally rather than re-baselined every poll.
        legacy_baseline = bool(item.id) and (
            item.config_json.get(PAGE_WATCH_FETCH_KEY) == PAGE_WATCH_FETCH_LEGACY_XCRAWL
        )
        if prior is None or legacy_baseline:
            # First observation — record the baseline, do not alert.
            store.upsert_page_watch_state(
                item.slug, content_hash, snapshot, links=links, db_path=db_path,
            )
            if legacy_baseline:
                self._clear_legacy_marker(item, db_path=db_path)
            logger.debug("page_watch: %s baseline captured", item.slug)
            observe(item, "First look: it noted the page as it is now. It tells you about changes from here on.")
            return []

        if prior.get("content_hash") == content_hash:
            if links and not prior.get("links"):
                # A baseline from before links were kept: record them now so
                # the next change can name its new headlines.
                store.upsert_page_watch_state(
                    item.slug, content_hash, prior.get("text_snapshot") or snapshot,
                    links=links, db_path=db_path,
                )
            observe(item, "No change on the page.")
            return []  # unchanged

        # Changed — summarise (one diff pass), advance the baseline, emit one Signal.
        old_snapshot = prior.get("text_snapshot") or ""
        if old_snapshot == snapshot and len(text) <= _MAX_TEXT_CHARS:
            # Back to the text last reported (a count went 40, 48, 40): the
            # hash moved since, the words did not. (A page longer than the
            # snapshot can differ past it, so only the hash speaks there.)
            store.upsert_page_watch_state(
                item.slug, content_hash, snapshot, links=links, db_path=db_path,
            )
            observe(item, "No change on the page.")
            return []
        pct, added, changes = _diff(old_snapshot, snapshot)
        # NOTE: at-most-once. We advance the stored baseline here, before the
        # pipeline inserts the Signal. If the process dies between this write
        # and the insert, this one change is not re-emitted (the next poll sees
        # the new hash as current). Acceptable for a monitoring poller; the
        # alternative (advance-after-insert) needs insertion feedback the
        # adapter doesn't have. The dedup_key still prevents double-emit.
        # (A change of only counts keeps the old text, below.)

        # What the change added, in words a person can act on: the headline
        # links that were not on the page last time (a news or listing page),
        # else the added text itself (a pricing or about page). A baseline
        # with no stored links (written before they were kept) reports none
        # as new, or every link on the page would read as news.
        new_links = new_headline_links(prior.get("links") or [], links)
        if (
            not new_links
            and (item.trigger_json or {}).get(TRIGGER_EVERY_CHANGE) is not True
            and only_counts_or_marks(old_snapshot, snapshot)
        ):
            # A counter ticking ("was 14, now 15"), a star count or a curly
            # quote turned straight says nothing new. The text compared next
            # time stays the one last reported, so a count that grows a little
            # at every check is still told once it has grown a lot in all
            # (40, 48, 58: the third check reads 40 to 58). The hash moves on,
            # so the same page is not read as a change again.
            store.upsert_page_watch_state(
                item.slug, content_hash, old_snapshot, links=links, db_path=db_path,
            )
            observe(item, "Only a count or punctuation changed on the page.")
            return []
        store.upsert_page_watch_state(
            item.slug, content_hash, snapshot, links=links, db_path=db_path,
        )
        snippet = _without_links(added[:_SUMMARY_SNIPPET_CHARS].strip())
        label = item.config_json.get("label") or _host_label(item.target)
        # Words replaced or removed say what the page used to say too.
        rewrote = changes and not all(line.startswith("added ") for line in changes.splitlines())
        if new_links:
            titles = "; ".join(link["text"] for link in new_links[:3])
            more = len(new_links) - 3
            summary_detail = f"new: {titles}" + (f" (+{more} more)" if more > 0 else "")
        elif rewrote:
            lines = changes.splitlines()
            # The rewrite, not an addition that happens to come first.
            pick = next((line for line in lines if not line.startswith("added ")), lines[0])
            first = _without_links(pick)[:_SUMMARY_SNIPPET_CHARS]
            summary_detail = f"changed: {first}"
        elif snippet:
            summary_detail = f"new text: {snippet}"
        else:
            summary_detail = "text removed"
        readable = "\n".join(
            f"- {link['text']} ({link['url']})" for link in new_links[:_MAX_NEW_LINKS]
        ) or (changes if rewrote else added)[:_ADDED_TEXT_CHARS]
        return [Signal(
            watchlist_id=item.id or 0,
            source_kind=self.kind,
            source_external_id=content_hash[:32],
            captured_at=datetime.now(UTC).isoformat(),
            normalized_summary=f"[{label}] page changed — {summary_detail}"[:500],
            raw_payload={
                "label": label,
                "target_url": item.target,
                "content_hash": content_hash,
                "change_summary": summary_detail,
                "changed_pct": pct,
                "added_text": added[:_ADDED_TEXT_CHARS],
                "changes": changes[:_ADDED_TEXT_CHARS],
                "new_links": new_links[:_MAX_NEW_LINKS],
                # Read by capture-time enrichment as the signal's detail.
                "summary": readable,
            },
            provenance_url=item.target,
            severity_hint=AlertSeverity.LOW,
            dedup_key=_make_dedup_key(item.slug, content_hash),
        )]

    async def _fetch_httpx(
        self, item: WatchlistItem,
    ) -> tuple[str, list[dict[str, str]]] | None:
        """Fetch via the keyless bounded httpx fetcher.

        Returns ``(normalized visible text, headline links)`` — the text is
        ``""`` when the page yields none — or ``None`` when the fetch itself
        failed.
        """
        max_bytes = get_settings().external_monitor_max_fetch_bytes
        try:
            body = await fetch_bounded(item.target, max_bytes)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.warning(
                "page_watch: fetch failed for %s (%s): %s",
                item.slug, item.target, exc,
            )
            return None
        except FetchOverflowError:
            logger.warning(
                "page_watch: %s exceeded byte cap — dropping tick", item.target,
            )
            return None
        return html_to_text(body), extract_headline_links(body, item.target)

    @staticmethod
    def _clear_legacy_marker(item: WatchlistItem, *, db_path: Path | None) -> None:
        """Drop the legacy ``fetch: xcrawl`` marker from the row's config so
        the next poll compares against the freshly captured baseline. The
        key is removed in place (no read-modify-write of the whole column),
        so a concurrent edit to another config key is kept. Best-effort: a
        failed update only means the baseline is re-captured once more."""
        if not item.id:
            return
        try:
            changed = store.remove_watchlist_config_key(
                item.id, PAGE_WATCH_FETCH_KEY, db_path=db_path,
            )
        except Exception:  # noqa: BLE001 — never let housekeeping sink a poll
            changed = 0
        if not changed:
            logger.warning(
                "page_watch: could not clear legacy fetch marker on %s", item.slug,
            )

    def matches_trigger(self, signal: Signal, item: WatchlistItem) -> bool:
        """Optional keyword filter — matched against the change summary + added text."""
        keywords = item.trigger_json.get("keywords") or []
        if not keywords:
            return True
        haystack = (
            signal.normalized_summary
            + " "
            + (signal.raw_payload.get("added_text") or "")
        ).lower()
        return any(str(kw).lower() in haystack for kw in keywords)


# --------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------- #


class _AnchorParser(HTMLParser):
    """Collect ``(href, visible text)`` for each <a> outside script/style.

    ``html.parser`` is a linear tokenizer, so a hostile page can't make this
    quadratic the way a regex over raw markup could."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROP_BLOCK_TAGS:
            self._skip += 1
        elif tag == "a":
            self._flush()
            self._href = next((v for k, v in attrs if k == "href" and v), None)
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_BLOCK_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._href is not None and not self._skip:
            self._text.append(data)

    def _flush(self) -> None:
        if self._href is not None and len(self.anchors) < _MAX_LINKS_PER_PAGE * 4:
            self.anchors.append((self._href, " ".join(self._text)))
        self._href = None
        self._text = []


def extract_headline_links(body: bytes, base_url: str) -> list[dict[str, str]]:
    """The page's title-like links as ``[{"text", "url"}]``, in page order.

    Absolute http(s) URLs on the watched page's own site only (its
    registrable domain), fragment and query stripped, one entry per URL: a
    link to another site is not the page's news and is never put in front of
    the person. Only the head of the body is parsed (``_LINK_SCAN_BYTES``).
    Best effort: a parse failure returns what was collected so far."""
    try:
        site = _bare_host(urlsplit(base_url).hostname)
    except ValueError:
        return []
    try:
        markup = body[:_LINK_SCAN_BYTES].decode("utf-8", errors="replace")
    except Exception:
        return []
    parser = _AnchorParser()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # noqa: BLE001 — malformed markup never sinks a poll
        logger.debug("page_watch: anchor parse stopped early on %s", base_url)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, raw_text in parser.anchors:
        # Page text, shown on cards and in chat: links and addresses in it go.
        text = _without_links(_WS_RE.sub(" ", raw_text).strip())
        if len(text) < _HEADLINE_MIN_CHARS or len(text.split()) < _HEADLINE_MIN_WORDS:
            continue
        try:
            url = urljoin(base_url, href.strip())
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not parts.netloc:
            continue
        if not site or not _same_site(_bare_host(parts.hostname), site):
            continue
        url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%:@!$&'()*+,;=-._~"), "", ""))
        if url in seen:
            continue
        seen.add(url)
        out.append({"text": text[:_HEADLINE_MAX_CHARS], "url": url})
        if len(out) >= _MAX_LINKS_PER_PAGE:
            break
    return out


def _without_links(text: str) -> str:
    """``text`` with links and email addresses removed, so a planted one in
    the page can't reach a card or a chat message."""
    from openexecutive.delegation.reminders import clean_text

    return " ".join(clean_text(text).replace("[link]", " ").split()) if text else ""


def _bare_host(host: str | None) -> str:
    host = (host or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _same_site(host: str, site: str) -> bool:
    """``host`` is the watched site or a subdomain of it (or it of
    ``host``): news.acme.example belongs to acme.example and back."""
    if not host:
        return False
    return host == site or host.endswith("." + site) or site.endswith("." + host)


def new_headline_links(
    old: list[dict[str, str]], new: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Links in ``new`` whose URL was not in ``old``. Empty when ``old`` is
    empty: with no record of last time, nothing can be called new."""
    if not old:
        return []
    old_urls = {str(link.get("url") or "") for link in old if isinstance(link, dict)}
    return [link for link in new if link.get("url") not in old_urls]


def html_to_text(body: bytes) -> str:
    """Reduce an HTML page to normalized, comparable visible text.

    Markup-insensitive on purpose: strips <script>/<style>/<noscript> blocks
    and comments, removes remaining tags, unescapes entities, and collapses
    all whitespace — so a re-minified or re-ordered-attribute page that reads
    the same does NOT register as a change. The reduction itself is
    ``utils.html_tags.visible_text``, shared with the chat's ``web_fetch``:
    one forward pass end to end, never a backtracking regex, because a page
    the server sends is the attacker's to shape.
    """
    try:
        markup = body.decode("utf-8", errors="replace")
    except Exception:
        return ""
    # Full normalized text — NOT truncated. The fetch is already byte-capped
    # (~2MB), and hashing the whole thing means detection has no blind spot;
    # snapshot/diff length is bounded separately at the call site.
    return visible_text(markup)


_LETTERS_RE = re.compile(r"[^a-z]+")
# A number that carries one of these is a price or a rate: always a change.
_MONEY_OR_RATE = frozenset("$€£¥₹%")
# A bare count: digits, with thousands commas.
_COUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+|\d+")
_EDGE_MARKS = ".,;:!?()[]{}\"'“”‘’"
# Words that make a number near them news: money, a rate, a price or plan,
# a size, a date, a version. Only a number with none of these nearby is a plain count.
_UNIT_WORDS = frozenset((
    "usd", "eur", "gbp", "jpy", "cad", "aud", "inr", "chf", "dollars", "euros", "pounds",
    "percent", "pct", "per", "apr", "apy", "bps", "mo", "month", "months", "monthly",
    "yr", "year", "years", "yearly", "annually", "k", "m", "bn", "thousand", "million", "billion", "trillion",
    "jan", "january", "feb", "february", "mar", "march", "april", "may", "jun",
    "june", "jul", "july", "aug", "august", "sep", "sept", "september", "oct", "october",
    "nov", "november", "dec", "december", "q1", "q2", "q3", "q4",
    "version", "v", "release", "build", "series", "round",
    "price", "prices", "priced", "pricing", "cost", "costs", "fee", "fees", "rate", "rates",
    "plan", "plans", "tier", "tiers", "seat", "seats", "user", "users", "points", "pts",
    "starter", "basic", "pro", "plus", "premium", "team", "business", "enterprise",
    "trial", "salary", "wage", "pay", "rent", "deposit", "discount", "off",
))
# How many words either side of a changed number are read for those words.
_UNIT_WINDOW = 3


# How far a count may move and still be a tick, not news (200 -> 2,000 is).
_SMALL_STEP = 0.25


def _small_steps(old: list[str], new: list[str]) -> bool:
    """Each changed count moved by a little: the same number of counts on
    both sides, each within ``_SMALL_STEP`` of the one it replaced."""
    def counts(words: list[str]) -> list[int]:
        out = []
        for word in words:
            core = word.strip(_EDGE_MARKS).replace(",", "")
            if core.isdigit():
                out.append(int(core))
        return out

    before, after = counts(old), counts(new)
    if len(before) != len(after):
        return False
    return all(abs(b - a) <= max(1, _SMALL_STEP * max(a, b)) for a, b in zip(before, after, strict=True))


def only_counts_or_marks(old: str, new: str) -> bool:
    """True when the two texts differ only in plain counts and punctuation:
    the same words in the same order once digits and marks are set aside,
    every changed number a bare count ("25", "1,204"; not a date, a time or
    a decimal), and nothing within a few words of it saying it is money, a
    rate, a size, a date or a version ("$", "USD", "%", "a month",
    "million", "June", "Version")."""
    old_words = old.split()
    new_words = new.split()
    # Past what can be compared, a change could hide anywhere: tell it.
    if old_words == new_words or max(len(old_words), len(new_words)) > _MAX_DIFF_WORDS:
        return False

    def letters(words: list[str]) -> list[str]:
        return [w for w in (_LETTERS_RE.sub("", word.lower()) for word in words) if w]

    if letters(old_words) != letters(new_words):
        return False

    def counted(word: str) -> bool:
        core = word.strip(_EDGE_MARKS)
        return not any(ch.isdigit() for ch in core) or _COUNT_RE.fullmatch(core) is not None

    def money_or_rate(word: str) -> bool:
        low = word.lower()
        return any(ch in _MONEY_OR_RATE for ch in word) or low.strip(_EDGE_MARKS) in _UNIT_WORDS or "/" in low

    sm = difflib.SequenceMatcher(None, old_words, new_words, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        changed = (*old_words[i1:i2], *new_words[j1:j2])
        if not all(counted(w) for w in changed):
            return False
        if not _small_steps(old_words[i1:i2], new_words[j1:j2]):
            return False
        # Only a moved number needs its neighbours read; a mark alone
        # ("team's" to "team’s") has none to be money.
        if not any(ch.isdigit() for w in changed for ch in w):
            continue
        around = (
            *old_words[max(0, i1 - _UNIT_WINDOW):i2 + _UNIT_WINDOW],
            *new_words[max(0, j1 - _UNIT_WINDOW):j2 + _UNIT_WINDOW],
        )
        if any(money_or_rate(w) for w in around):
            return False
    return True


def _diff(old: str, new: str) -> tuple[int, str, str]:
    """Return (percent-changed, added-text, changes) in a single diff pass.

    ``changes`` says what each change was, a line each: ``was "…" now "…"``
    for replaced words, ``removed "…"`` and ``added "…"``. The added text
    alone can't tell "only with written permission" turning into "without
    needing permission" from a new sentence, so whoever reads the change
    gets both sides.

    Word lists are capped at ``_MAX_DIFF_WORDS`` before the (O(N·M),
    autojunk-off) SequenceMatcher runs, so a high-entropy page can't make the
    summary computation pathological. The summary is best-effort over the
    capped prefix; change *detection* (the content hash) is unaffected.
    """
    old_words = old.split()[:_MAX_DIFF_WORDS]
    new_words = new.split()[:_MAX_DIFF_WORDS]
    sm = difflib.SequenceMatcher(None, old_words, new_words, autojunk=False)
    pct = int(round((1.0 - sm.ratio()) * 100))
    chunks: list[str] = []
    changes: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        was = " ".join(old_words[i1:i2])
        now = " ".join(new_words[j1:j2])
        if tag in ("insert", "replace") and now:
            chunks.append(now)
        # Each side is cut on its own, so a long passage never pushes the
        # other side off a line that is cut later.
        was, now = _side(was), _side(now)
        if tag == "replace":
            changes.append(f'was "{was}" now "{now}"')
        elif tag == "delete" and was:
            changes.append(f'removed "{was}"')
        elif tag == "insert" and now:
            changes.append(f'added "{now}"')
    return pct, " … ".join(chunks), "\n".join(changes)


def _side(text: str) -> str:
    return text if len(text) <= _CHANGE_SIDE_CHARS else text[: _CHANGE_SIDE_CHARS - 1].rstrip() + "…"


def _host_label(url: str) -> str:
    from urllib.parse import urlparse

    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return "page"
    parts = [p for p in host.split(".") if p and p not in {"www"}]
    return parts[0] if parts else host or "page"


def _make_dedup_key(slug: str, content_hash: str) -> str:
    """Fold slug + UTC date + content hash, mirroring the stock adapter.

    Including the date means a page that returns to a previously-seen state on
    a LATER day re-alerts (a genuine new change event), while the same change
    seen twice in one day collapses — without the date, an oscillating page
    (A→B→A→B) would have its repeat transitions silently deduped forever.
    """
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    payload = f"{slug}\x00{today}\x00{content_hash}".encode()
    digest = hashlib.sha256(payload).hexdigest()[:32]
    return f"page_watch:{digest}"
