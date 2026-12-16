"use client";

import type { ReactNode } from "react";
import { CouncilMark } from "./BrandMark";

// The one "still working" line every kind of turn shows: the small working
// mark and what it is doing right now, in plain grey words, with moving dots
// after them and the time once a turn has run a few seconds, so it plainly
// reads as work going on. A turn with steps to show makes the line
// itself the thing to tap ("›"). No pill, no box: the answer is what stands
// out, not the line under it.
export default function WorkingLine({
  label,
  elapsed,
  showMark = true,
  icon,
  onOpen,
  open,
  dialog = false,
}: {
  label: string;
  elapsed?: string | null;
  // Off where the Executive's working mark already shows beside the line.
  showMark?: boolean;
  // The app or site the step is on, by its own icon.
  icon?: ReactNode;
  onOpen?: () => void;
  // Set when the line opens a list in place (▾ while open).
  open?: boolean;
  // Set when the line opens a panel.
  dialog?: boolean;
}) {
  const body = (
    <>
      {showMark && <CouncilMark consulting className="h-4 w-4 flex-shrink-0 text-accent" />}
      {icon}
      <span className="min-w-0 truncate" aria-live="polite">
        {label}
      </span>
      <span className="working-dots -ml-2 flex-shrink-0" aria-hidden="true">
        <span>.</span>
        <span>.</span>
        <span>.</span>
      </span>
      {elapsed && <span className="flex-shrink-0 text-fg-subtle tabular-nums">· {elapsed}</span>}
      {onOpen && (
        <span className="flex-shrink-0 text-fg-subtle" aria-hidden="true">
          {open ? "▾" : "›"}
        </span>
      )}
    </>
  );
  const line = "flex max-w-full items-center gap-2 text-sm text-fg-muted";
  return onOpen ? (
    <button
      type="button"
      onClick={onOpen}
      aria-haspopup={dialog ? "dialog" : undefined}
      aria-expanded={open}
      className={`${line} text-left hover:text-fg cursor-pointer`}
    >
      {body}
    </button>
  ) : (
    <div className={line} aria-label="Thinking">
      {body}
    </div>
  );
}
