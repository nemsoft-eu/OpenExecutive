"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  editStandingFact,
  listStandingFacts,
  retireStandingFact,
  editOwnDecision,
  removeOwnDecision,
  shareDecision,
  type StandingFact,
} from "@/lib/api";
import Button from "@/components/ui/Button";
import OverflowMenu from "@/components/ui/OverflowMenu";
import { EmptyState, formatDate } from "./shared";
import { PageSpinner } from "@/components/ui/Spinner";

// The "what stuck" view: facts and corrections the principal or a teammate
// told the Executive to keep (the `remember_fact` chat tool) and company-profile
// fields changed from chat (`update_company_profile`). Active facts are read by
// every prompt that produces output — chat, briefs, scheduled runs, the alert
// review — so this is where the owner checks a correction actually held, and
// edits or retires one that no longer holds. A teammate's fact is marked with
// their name and is in use at once, as the owner's is. Only a decision copied
// in from mail waits for the principal's OK (listed first, with Approve and Decline).

const EMPTY =
  "No corrections yet — when you correct a figure or a fact in chat, the Executive keeps it here and uses it everywhere.";

const KIND_LABEL: Record<StandingFact["kind"], string> = {
  fact: "Fact",
  correction: "Correction",
  profile: "Profile",
};

const KIND_PILL: Record<StandingFact["kind"], string> = {
  fact: "bg-sky-500/15 text-sky-500 border-sky-500/30",
  correction: "bg-amber-500/15 text-amber-500 border-amber-500/30",
  profile: "bg-emerald-500/15 text-emerald-500 border-emerald-500/30",
};

// The reason memory/facts.py gives the old decisions it set aside unasked;
// one the owner declined by hand keeps saying Declined.
const SET_ASIDE_REASON = "picked up from mail or a chat app, never confirmed";

const HISTORY_STATUSES = new Set<StandingFact["status"]>(["superseded", "retired", "declined"]);

function channelLabel(channel: string): string {
  // A decision copied from the older decisions list: where it came from.
  if (channel.startsWith("decisions:")) channel = channel.slice("decisions:".length);
  if (!channel) return "chat";
  if (channel === "web") return "web chat";
  if (channel === "google_chat") return "Google Chat";
  return channel.charAt(0).toUpperCase() + channel.slice(1);
}

export default function CorrectionsTab({ onCount }: { onCount: (n: number) => void }) {
  const [facts, setFacts] = useState<StandingFact[]>([]);
  const [retirable, setRetirable] = useState<Set<number>>(new Set());
  const [shareable, setShareable] = useState<Set<number>>(new Set());
  const [unshareable, setUnshareable] = useState<Set<number>>(new Set());
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [showHistory, setShowHistory] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const page = await listStandingFacts();
      setFacts(page.facts);
      setRetirable(new Set(page.retirable_ids ?? []));
      setShareable(new Set(page.shareable_ids ?? []));
      setUnshareable(new Set(page.unshareable_ids ?? []));
      setFailed(false);
      onCount(page.facts.filter((f) => f.status === "active").length);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [onCount]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const handleRetire = useCallback(
    async (fact: StandingFact) => {
      if (!window.confirm(`Stop using this everywhere?\n\n${fact.statement}`)) return;
      try {
        // A private decision is its person's own: its own routes, open to
        // every teammate.
        if (fact.private_to_person_id != null) await removeOwnDecision(fact.id);
        else await retireStandingFact(fact.id);
      } catch {
        window.alert("Failed to retire.");
        return;
      }
      void refresh();
    },
    [refresh],
  );

  const handleEdit = useCallback(
    async (fact: StandingFact, statement: string) => {
      if (fact.private_to_person_id != null) await editOwnDecision(fact.id, statement);
      else await editStandingFact(fact.id, statement);
      void refresh();
    },
    [refresh],
  );

  const handleShare = useCallback(
    async (fact: StandingFact, shared: boolean) => {
      try {
        await shareDecision(fact.id, shared);
      } catch (err) {
        window.alert(err instanceof Error ? err.message : "Couldn't change who sees it");
        return;
      }
      void refresh();
    },
    [refresh],
  );

  if (loading) return <PageSpinner />;
  if (failed) return <EmptyState message="Corrections are unavailable right now." />;

  const active = facts.filter((f) => f.status === "active");
  const history = facts.filter((f) => HISTORY_STATUSES.has(f.status));
  const byId = new Map(facts.map((f) => [f.id, f]));

  return (
    <div className="space-y-3 py-3">
      {facts.length === 0 ? (
        <EmptyState message={EMPTY} />
      ) : (
        <p className="text-sm text-fg-muted">
          These hold in every conversation, brief, scheduled run and alert review.
        </p>
      )}
      {facts.length > 0 &&
        (active.length === 0 ? (
          <div className="text-[15px] text-fg-muted py-4">Nothing active — every correction has been replaced or retired.</div>
        ) : (
          <div className="divide-y divide-line">
            {active.map((f) => (
              <FactRow
                key={f.id}
                fact={f}
                onRetire={retirable.has(f.id) && f.kind !== "profile" ? () => handleRetire(f) : undefined}
                onEdit={retirable.has(f.id) && f.kind !== "profile" ? (text) => handleEdit(f, text) : undefined}
                onShare={shareable.has(f.id) ? () => handleShare(f, true) : undefined}
                onMakePrivate={unshareable.has(f.id) ? () => handleShare(f, false) : undefined}
              />
            ))}
          </div>
        ))}
      {history.length > 0 && (
        <div>
          <button
            onClick={() => setShowHistory((v) => !v)}
            className="h-10 text-sm font-medium text-accent hover:underline"
          >
            {showHistory ? "Hide" : "Show"} history ({history.length})
          </button>
          {showHistory && (
            <div className="divide-y divide-line opacity-70">
              {history.map((f) => (
                <FactRow key={f.id} fact={f} replacedBy={f.superseded_by ? byId.get(f.superseded_by) : undefined} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function FactRow({
  fact,
  onRetire,
  onEdit,
  onShare,
  onMakePrivate,
  replacedBy,
}: {
  fact: StandingFact;
  onRetire?: () => void;
  onEdit?: (statement: string) => Promise<void>;
  onShare?: () => void;
  onMakePrivate?: () => void;
  replacedBy?: StandingFact;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(fact.statement);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    if (!onEdit) return;
    setSaving(true);
    setError("");
    try {
      await onEdit(draft.trim());
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't save that change");
    } finally {
      setSaving(false);
    }
  };
  const menu = [
    ...(onEdit ? [{ label: "Edit", onSelect: () => { setDraft(fact.statement); setEditing(true); } }] : []),
    ...(onMakePrivate ? [{ label: "Make private", onSelect: onMakePrivate }] : []),
    ...(onRetire ? [{ label: "Retire (stop using it)", danger: true, onSelect: onRetire }] : []),
  ];
  return (
    <div className="py-3.5">
      <div className="flex items-start justify-between gap-3 mb-1.5">
        <div className="flex flex-wrap items-center gap-2 text-sm text-fg-muted min-w-0 pt-1.5">
          <span className={`px-2 py-0.5 rounded border font-medium ${KIND_PILL[fact.kind]}`}>
            {fact.decision ? "Decision" : KIND_LABEL[fact.kind]}
          </span>
          <span className="truncate" title={fact.subject}>{fact.subject}</span>
          <span>· {formatDate(fact.created_at)} via {channelLabel(fact.source_channel)}</span>
          {fact.recorded_by_role === "teammate" && (
            <span className="text-fg">· per {fact.recorded_by_name || "a teammate"}</span>
          )}
          {fact.private_to_person_id != null && (
            <span className="px-2 py-0.5 rounded border border-line font-medium text-fg">Only you</span>
          )}
        </div>
        {onShare && !editing && (
          <Button variant="secondary" size="sm" className="shrink-0 !h-10" onClick={onShare}>
            Share with team
          </Button>
        )}
        {menu.length > 0 && !editing && <OverflowMenu size="sm" label="Correction actions" items={menu} />}
        {fact.kind === "profile" && fact.status === "active" && (
          <Link
            href="/company-profile"
            className="shrink-0 h-9 inline-flex items-center text-sm font-medium text-accent hover:underline"
          >
            Company profile
          </Link>
        )}
      </div>
      {editing ? (
        <div className="space-y-2">
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            rows={2}
            maxLength={600}
            aria-label="What it should say"
            className="w-full rounded-md border border-line bg-surface px-3 py-2 text-[15px] text-fg"
          />
          {error && <p className="text-sm text-fg-muted">{error}</p>}
          <div className="flex gap-2">
            <Button
              variant="primary"
              size="sm"
              className="!h-10"
              disabled={saving || !draft.trim() || draft.trim() === fact.statement}
              onClick={() => void save()}
            >
              {saving ? "Saving…" : "Save"}
            </Button>
            <Button variant="secondary" size="sm" className="!h-10" disabled={saving} onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <div className="text-[15px] text-fg">
          {fact.statement}
          {fact.decision && fact.outcome && (
            <div className="text-sm text-fg-muted mt-1">Outcome: {fact.outcome}</div>
          )}
        </div>
      )}
      {fact.previous_statement && (
        <div className="text-sm text-fg-muted mt-0.5">
          <span className="line-through">{fact.previous_statement}</span>
        </div>
      )}
      {fact.source_quote && (
        <div className="text-sm text-fg-subtle italic mt-1 line-clamp-2" title={fact.source_quote}>
          “{fact.source_quote}”
        </div>
      )}
      {fact.status === "superseded" && (
        <div className="text-sm text-fg-subtle mt-1">
          Replaced{replacedBy ? ` by: ${replacedBy.statement}` : ""}
        </div>
      )}
      {(fact.status === "retired" || fact.status === "declined") && (
        <div className="text-sm text-fg-subtle mt-1">
          {fact.status !== "declined" ? "Retired" : fact.retired_reason === SET_ASIDE_REASON ? "Set aside" : "Declined"} {fact.retired_at ? formatDate(fact.retired_at) : ""}
          {fact.retired_reason ? ` — ${fact.retired_reason}` : ""}
        </div>
      )}
    </div>
  );
}
