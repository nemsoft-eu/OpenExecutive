"use client";

import { useState } from "react";
import WorkingLine from "./WorkingLine";
import { plainLabel } from "@/lib/turnStatus";
import {
  FOUND_SHOWN,
  USED_SHOWN,
  detailsSummary,
  firstFew,
  newestFew,
  readChips,
  type ReadCounts,
  type TurnProgress,
} from "@/lib/turnSteps";

// A long turn while it works (lib/turnSteps.ts): one plain line for what it
// is doing right now (components/WorkingLine), the time once it has run a
// while. Tapping the line opens what it has used and found so far ("7
// sources · 3 found"). Closed by default, so the turn takes one line however
// long it runs. Stop is the chat bar's.
export default function TurnSteps({
  progress,
  reads,
  liveLine,
  elapsed,
  handingOver,
  showMark = true,
}: {
  progress: TurnProgress | null;
  reads: ReadCounts;
  liveLine: string | null;
  elapsed: string | null;
  handingOver: boolean;
  // Off where the Executive's working mark already shows beside the line.
  showMark?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const named = Boolean(progress && progress.used.length > 0);
  const used = named
    ? firstFew(progress?.used ?? [], USED_SHOWN)
    : firstFew(readChips(reads), USED_SHOWN);
  const found = newestFew(progress?.found ?? [], FOUND_SHOWN);
  const summary = detailsSummary(progress, reads);
  const line = handingOver
    ? "Writing up what I have so far"
    : plainLabel(liveLine || progress?.now || progress?.task);
  return (
    <div className="mb-6 max-w-xl">
      <WorkingLine
        label={line}
        elapsed={elapsed}
        showMark={showMark}
        onOpen={summary ? () => setOpen((v) => !v) : undefined}
        open={summary ? open : undefined}
      />
      {open && summary && (
        <div className="ml-2 mt-2 border-l-2 border-line pl-3 text-sm space-y-1">
          <p className="text-xs text-fg-subtle">{summary}</p>
          {used.shown.length > 0 && (
            <p className="text-fg-muted">
              {used.shown.join(", ")}
              {used.more > 0 && ` +${used.more} more`}
            </p>
          )}
          {found.earlier > 0 && <p className="text-xs text-fg-muted">+{found.earlier} earlier</p>}
          {found.shown.map((f, i) => (
            <p key={`${i}-${f}`} className="text-fg">
              {f}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
