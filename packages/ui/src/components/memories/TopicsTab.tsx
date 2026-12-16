"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import Button from "@/components/ui/Button";
import { PageSpinner } from "@/components/ui/Spinner";
import {
  editTopicPage,
  forgetTopicPage,
  getHistory,
  listStandingFacts,
  listTopicPages,
  listWorkedOut,
  removeTopicLine,
  type StandingFact,
  type TopicKind,
  type TopicLine,
  type TopicPage,
  type WorkedOutFigure,
} from "@/lib/api";
import type { HistoryNote } from "@/lib/history";
import { aboutPage } from "@/lib/topicRelated";

import { AboutYouBlock } from "./KnowsOverview";
import { EmptyState, formatDate } from "./shared";

// Memory → Topics: one page per thing the signed-in person works on with the
// Executive (memory.topics): where it stands, what it knows and what it did.
// The look-back keeps them up to date after each chat; the person renames a
// page, rewrites where it stands, removes a line, or forgets the page.
// Theirs alone. `?page=<id>` opens one page, with the facts, decisions,
// figures and notes the person can read that are about it (their own
// stores, picked here by the page's name), and on their You page what it
// learned about them and what they said.

const NOTHING_YET =
  "Nothing here yet. After we talk about something, I keep a page for it: what I know, where it stands, and what I've done.";

export const KIND_MARK: Record<TopicKind, string> = {
  you: "🙂",
  person: "👤",
  company: "🏢",
  project: "🚀",
  errand: "🧭",
};

/** "Dec 5", or with the year when it isn't this one. */
export function topicDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
}

/** The line under a page's title in a list: where it stands, else its newest known line. */
export function topicSummary(page: TopicPage): string {
  return page.stands || page.known[0]?.text || page.done[0]?.text || "";
}

export default function TopicsTab() {
  const wanted = Number(useSearchParams().get("page") ?? "");
  // undefined while loading; null when this viewer keeps none.
  const [pages, setPages] = useState<TopicPage[] | null | undefined>(undefined);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    listTopicPages()
      .then((rows) => {
        if (!cancelled) setPages(rows);
      })
      .catch(() => {
        if (cancelled) return;
        setFailed(true);
        setPages([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (pages === undefined) return <PageSpinner />;
  if (failed) return <EmptyState message="Couldn't load your topics. Try again in a moment." />;
  if (pages === null) {
    return <EmptyState message="This is kept for people on the People list, once they're signed in." />;
  }
  const open = pages.find((p) => p.id === wanted);
  if (open) {
    return (
      <TopicPageView
        page={open}
        onChanged={(next) => setPages((rows) => (rows ?? []).map((r) => (r.id === next.id ? next : r)))}
        onForgotten={() => setPages((rows) => (rows ?? []).filter((r) => r.id !== open.id))}
      />
    );
  }
  if (pages.length === 0) return <EmptyState message={NOTHING_YET} />;
  return <TopicsHome topics={pages} all />;
}

/** Whether ``query`` is in the page's name or any of its lines. */
function pageHas(page: TopicPage, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return [page.title, page.stands, ...page.known.map((l) => l.text), ...page.done.map((l) => l.text)].some((t) =>
    t.toLowerCase().includes(q),
  );
}

const PREVIEW_TOPICS = 8;

/** The way into what it knows: a search box, the person's You page, then
 *  their other pages newest first (a few, or ``all``). Nothing when topic
 *  pages aren't kept for this person (``topics`` null). */
export function TopicsHome({ topics, all = false }: { topics: TopicPage[] | null | undefined; all?: boolean }) {
  const [query, setQuery] = useState("");
  const you = topics?.find((p) => p.kind === "you");
  const others = useMemo(
    () =>
      (topics ?? [])
        .filter((p) => p.kind !== "you" && pageHas(p, query))
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
    [topics, query],
  );
  if (topics === null) return null;
  if (topics === undefined) return <PageSpinner />;
  const shown = all || query ? others : others.slice(0, PREVIEW_TOPICS);
  return (
    <div className="space-y-4">
      <input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Find a topic…"
        aria-label="Find a topic"
        className="w-full bg-surface border border-line rounded-2xl px-4 py-3 text-[15px] text-fg placeholder:text-fg-muted focus:outline-none focus:ring-2 focus:ring-accent/40"
      />
      {you && pageHas(you, query) && (
        <div className="rounded-2xl border border-accent/40 bg-surface px-4 ring-4 ring-accent/10">
          <TopicRow page={you} summary={topicSummary(you) || "Home, family, how you like things done"} />
        </div>
      )}
      {topics.length === 0 ? (
        <p className="px-1 text-[15px] text-fg-muted">{NOTHING_YET}</p>
      ) : (
        <div>
          <h3 className="px-1 text-xs font-semibold uppercase tracking-wide text-fg-muted">Topics · newest first</h3>
          {shown.length === 0 ? (
            <p className="mt-2 px-1 text-[15px] text-fg-muted">
              {query ? "Nothing here matches that." : "Nothing yet. After we talk about something, its page shows up here."}
            </p>
          ) : (
            <ul className="mt-2 rounded-2xl border border-line bg-surface px-4 divide-y divide-line">
              {shown.map((p) => (
                <li key={p.id}>
                  <TopicRow page={p} />
                </li>
              ))}
            </ul>
          )}
          {!all && !query && others.length > PREVIEW_TOPICS && (
            <Link
              href="/memories?tab=topics"
              className="mt-2 inline-flex h-10 items-center rounded-xl px-2 text-sm font-semibold text-accent hover:bg-surface-overlay transition-colors"
            >
              All {others.length} topics ›
            </Link>
          )}
        </div>
      )}
    </div>
  );
}

export function TopicRow({ page, summary }: { page: TopicPage; summary?: string }) {
  return (
    <Link
      href={`/memories?tab=topics&page=${page.id}`}
      className="flex items-center gap-3 py-3 min-w-0 group"
    >
      <span className="shrink-0 grid h-10 w-10 place-items-center rounded-xl bg-surface-overlay text-lg" aria-hidden>
        {KIND_MARK[page.kind] ?? "🧭"}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-semibold text-fg break-words group-hover:underline">{page.title}</span>
        <span className="block text-sm text-fg-muted break-words line-clamp-1">{summary ?? topicSummary(page)}</span>
      </span>
      {page.new_lines > 0 && (
        <span className="shrink-0 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-semibold text-emerald-600">
          {page.new_lines} new
        </span>
      )}
      <span className="shrink-0 hidden sm:inline text-sm text-fg-muted">Updated {topicDate(page.updated_at)}</span>
    </Link>
  );
}

function SectionTitle({ children }: { children: string }) {
  return <h3 className="mt-6 text-xs font-semibold uppercase tracking-wide text-fg-muted">{children}</h3>;
}

function TopicPageView({
  page,
  onChanged,
  onForgotten,
}: {
  page: TopicPage;
  onChanged: (p: TopicPage) => void;
  onForgotten: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(page.title);
  const [stands, setStands] = useState(page.stands);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (what: () => Promise<void>, fallback: string) => {
    setBusy(true);
    setError(null);
    try {
      await what();
    } catch (err) {
      setError(err instanceof Error ? err.message : fallback);
    } finally {
      setBusy(false);
    }
  };

  const removeLine = (line: TopicLine) =>
    run(async () => onChanged(await removeTopicLine(page.id, line.id)), "Couldn't remove it.");

  return (
    <div className="py-4">
      <Link href="/memories?tab=topics" className="text-sm font-semibold text-accent hover:underline">
        ‹ All topics
      </Link>
      <div className="mt-3 flex items-center gap-3">
        <span className="grid h-12 w-12 place-items-center rounded-xl bg-surface-overlay text-2xl" aria-hidden>
          {KIND_MARK[page.kind] ?? "🧭"}
        </span>
        {editing && !page.company ? (
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            aria-label="Page name"
            className="min-w-0 flex-1 bg-surface border border-line rounded-xl px-3 py-2.5 text-lg font-semibold text-fg focus:outline-none focus:ring-2 focus:ring-accent/40"
          />
        ) : (
          <h2 className="min-w-0 text-2xl font-bold text-fg break-words">{page.title}</h2>
        )}
      </div>
      <p className="mt-1 text-sm text-fg-muted">
        Updated {topicDate(page.updated_at)} · {page.company ? "everyone on your team sees this" : "only you see this"}
        {page.title_outside ? " · name from something I read" : ""}
      </p>
      {page.kind === "project" && page.can_edit ? (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <span className="text-sm text-fg-muted">
            {page.finished ? "This project is finished." : "This project is still going."}
          </span>
          <Button
            variant="ghost"
            size="sm"
            className="!h-9"
            disabled={busy}
            onClick={() =>
              void run(
                async () => onChanged(await editTopicPage(page.id, { finished: !page.finished })),
                "Couldn't save that change.",
              )
            }
          >
            {page.finished ? "Put back in play" : "Mark finished"}
          </Button>
        </div>
      ) : null}

      <SectionTitle>Where it stands</SectionTitle>
      {editing ? (
        <textarea
          value={stands}
          onChange={(e) => setStands(e.target.value)}
          rows={3}
          aria-label="Where it stands"
          className="mt-2 w-full bg-surface border border-line rounded-xl px-3 py-2.5 text-[15px] text-fg focus:outline-none focus:ring-2 focus:ring-accent/40"
        />
      ) : (
        <p className="mt-2 rounded-xl bg-surface-overlay px-4 py-3 text-[15px] text-fg leading-relaxed">
          {page.stands || "Nothing yet."}
          {page.stands && page.stands_outside ? (
            <span className="block mt-1 text-sm text-fg-muted">From something I read</span>
          ) : null}
        </p>
      )}

      <SectionTitle>What I know</SectionTitle>
      {page.known.length === 0 ? (
        <p className="mt-2 text-[15px] text-fg-muted">Nothing yet.</p>
      ) : (
        <ul className="mt-1 divide-y divide-line">
          {page.known.map((line) => (
            <li key={line.id} className="flex items-start gap-3 py-3 min-w-0">
              <div className="min-w-0 flex-1">
                <div className={`text-[15px] text-fg break-words ${line.new ? "font-semibold" : ""}`}>{line.text}</div>
                <div className="text-sm text-fg-muted mt-0.5">
                  {line.by === "person" ? "You changed it" : line.source || "Kept"}, {topicDate(line.at)}
                  {line.from_outside ? " · from something I read" : ""}
                </div>
              </div>
              {page.can_edit ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void removeLine(line)}
                  aria-label={`Remove ${line.text}`}
                  className="shrink-0 min-h-touch px-2 text-sm text-fg-muted rounded-lg hover:bg-surface-overlay"
                >
                  Remove
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      <SectionTitle>What I&apos;ve done</SectionTitle>
      {page.done.length === 0 ? (
        <p className="mt-2 text-[15px] text-fg-muted">Nothing yet.</p>
      ) : (
        <ul className="mt-1 divide-y divide-line">
          {page.done.map((line) => (
            <li key={line.id} className="flex items-start gap-4 py-3 min-w-0">
              <span className="shrink-0 w-14 pt-0.5 text-sm text-fg-muted">{topicDate(line.at)}</span>
              <span className="min-w-0 flex-1 text-[15px] text-fg break-words">{line.text}</span>
              {page.can_edit ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void removeLine(line)}
                  aria-label={`Remove ${line.text}`}
                  className="shrink-0 min-h-touch px-2 text-sm text-fg-muted rounded-lg hover:bg-surface-overlay"
                >
                  Remove
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      <AlsoKept page={page} />

      {error && <p className="mt-4 text-sm text-red-500">{error}</p>}
      {/* Only who can change the page sees how to: the company's page is read by everyone. */}
      <div className={page.can_edit ? "mt-6 flex flex-wrap items-center gap-2" : "hidden"}>
        {editing ? (
          <>
            <Button
              variant="primary"
              size="sm"
              className="!h-10"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  // The company's own page keeps its name: it is found by it.
                  onChanged(await editTopicPage(page.id, page.company ? { stands } : { title, stands }));
                  setEditing(false);
                }, "Couldn't save that change.")
              }
            >
              Save
            </Button>
            <Button variant="ghost" size="sm" className="!h-10" disabled={busy} onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </>
        ) : confirming ? (
          <>
            <Button
              variant="ghost"
              size="sm"
              className="!h-10 !text-red-500"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await forgetTopicPage(page.id);
                  // Back to the list, which no longer has it.
                  onForgotten();
                }, "Couldn't remove it.")
              }
            >
              Forget it
            </Button>
            <Button variant="ghost" size="sm" className="!h-10" disabled={busy} onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </>
        ) : (
          <>
            <Button
              variant="ghost"
              size="sm"
              className="!h-10"
              onClick={() => {
                setTitle(page.title);
                setStands(page.stands);
                setEditing(true);
              }}
            >
              Edit
            </Button>
            <Button variant="ghost" size="sm" className="!h-10 !text-fg-muted" onClick={() => setConfirming(true)}>
              Forget this page
            </Button>
          </>
        )}
      </div>
    </div>
  );
}

const PREVIEW_NOTES = 5;

interface Kept {
  facts: StandingFact[];
  figures: WorkedOutFigure[];
  notes: HistoryNote[];
}

/** What else it keeps that is about this page, from the stores the person
 *  can already read: decisions, facts and figures that name it, and their
 *  own notes that do. On their You page: the facts about them, and what it
 *  learned from talking with them with what they said (About you). */
function AlsoKept({ page }: { page: TopicPage }) {
  const [kept, setKept] = useState<Kept | null>(null);
  useEffect(() => {
    let cancelled = false;
    // Each list on its own: one that can't be read leaves the others.
    void Promise.all([
      listStandingFacts().then((p) => p.facts.filter((f) => f.status === "active" && f.kind !== "profile")).catch(() => []),
      listWorkedOut().then((rows) => rows ?? []).catch(() => []),
      getHistory().then((h) => (h ? h.notes : [])).catch(() => []),
    ]).then(([facts, figures, notes]) => {
      if (!cancelled) setKept({ facts, figures, notes });
    });
    return () => {
      cancelled = true;
    };
  }, []);
  if (kept === null) return null;

  if (page.kind === "you") {
    // A fact kept for one person alone is about them ("remember that I…").
    const aboutYou = kept.facts.filter((f) => !f.decision && f.private_to_person_id != null);
    return (
      <>
        {aboutYou.length > 0 && (
          <>
            <SectionTitle>What you told me about you</SectionTitle>
            <KeptList rows={aboutYou.map((f) => ({ key: `f${f.id}`, text: f.statement, detail: `You told me, ${topicDate(f.created_at)}`, href: "/memories?tab=corrections" }))} />
          </>
        )}
        <div className="mt-6">
          <AboutYouBlock />
        </div>
      </>
    );
  }

  const decided = aboutPage(kept.facts.filter((f) => f.decision), page.title, (f) => `${f.subject} ${f.statement}`);
  const facts = aboutPage(kept.facts.filter((f) => !f.decision), page.title, (f) => `${f.subject} ${f.statement}`);
  const figures = aboutPage(kept.figures, page.title, (f) => `${f.subject} ${f.figure}`);
  const notes = aboutPage(kept.notes, page.title, (n) => `${n.subject} ${n.counterpart} ${n.correction || n.summary}`);
  return (
    <>
      {decided.length > 0 && (
        <>
          <SectionTitle>Decided</SectionTitle>
          <KeptList
            rows={decided.map((f) => ({
              key: `d${f.id}`,
              text: f.statement,
              detail: `Decided ${topicDate(f.created_at)}${f.outcome ? ` · outcome: ${f.outcome}` : ""}`,
              href: "/memories?tab=corrections",
            }))}
          />
        </>
      )}
      {facts.length + figures.length > 0 && (
        <>
          <SectionTitle>Also kept about this</SectionTitle>
          <KeptList
            rows={[
              ...facts.map((f) => ({
                key: `f${f.id}`,
                text: f.statement,
                detail: `${f.recorded_by_role === "teammate" ? `${(f.recorded_by_name || "A teammate").split(" ")[0]} told me` : "You told me"}, ${topicDate(f.created_at)}`,
                href: "/memories?tab=corrections",
              })),
              ...figures.map((f) => ({
                key: `g${f.id}`,
                text: `${f.subject}: ${f.figure}`,
                detail: `I worked it out${f.source ? ` from ${f.source}` : ""}, ${topicDate(f.as_of || f.created_at)}`,
                href: "/memories?tab=worked_out",
              })),
            ]}
          />
        </>
      )}
      {notes.length > 0 && (
        <>
          <SectionTitle>Your notes</SectionTitle>
          <KeptList
            rows={notes.slice(0, PREVIEW_NOTES).map((n) => ({
              key: `n${n.id}`,
              text: n.correction || n.summary,
              detail: formatDate(n.occurred_at || n.created_at),
              href: "/memories?tab=history",
            }))}
          />
        </>
      )}
    </>
  );
}

function KeptList({ rows }: { rows: { key: string; text: string; detail: string; href: string }[] }) {
  return (
    <ul className="mt-1 divide-y divide-line">
      {rows.map((r) => (
        <li key={r.key} className="py-3 min-w-0">
          <Link href={r.href} className="group block min-w-0" title="Open to edit">
            <span className="block text-[15px] text-fg break-words group-hover:underline">{r.text}</span>
            <span className="block text-sm text-fg-muted mt-0.5">{r.detail}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
