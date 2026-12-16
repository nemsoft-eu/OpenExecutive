"use client";

import { useEffect, useId, useState } from "react";

import { talkingMark, WORKING_LEVEL } from "@/lib/talkingMotion";

type BrandMarkSize = "xs" | "sm" | "md" | "lg";

const BOX_CLASSES: Record<BrandMarkSize, string> = {
  xs: "w-5 h-5 rounded-full bg-indigo-600 flex items-center justify-center",
  sm: "w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center shadow-lg shadow-indigo-500/20",
  md: "w-7 h-7 rounded-full bg-indigo-600 flex items-center justify-center shadow-lg shadow-indigo-500/20",
  lg: "w-12 h-12 rounded-2xl bg-indigo-600 flex items-center justify-center shadow-xl shadow-indigo-500/25",
};

const MARK_CLASSES: Record<BrandMarkSize, string> = {
  xs: "w-5 h-5 text-white",
  sm: "w-7 h-7 text-white",
  md: "w-7 h-7 text-white",
  lg: "w-12 h-12 text-white",
};

// The nine specialists' seats, on a ring of radius 14 around the Executive at
// (24, 24), starting at twelve o'clock.
const SEATS: ReadonlyArray<readonly [number, number]> = [
  [24, 10],
  [33, 13.28],
  [37.79, 21.57],
  [36.12, 31],
  [28.79, 37.16],
  [19.21, 37.16],
  [11.88, 31],
  [10.21, 21.57],
  [15, 13.28],
];

/** Seconds since the working motion started, about 30 times a second; null
 *  while it should be still (off, or reduced motion). */
function useTalkClock(on: boolean): number | null {
  const [t, setT] = useState<number | null>(null);
  useEffect(() => {
    if (!on) return;
    // Reduced motion: no loop at all, the mark stays still.
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0;
    let last = 0;
    let start = 0;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (!start) start = now;
      if (now - last < 33) return;
      last = now;
      setT((now - start) / 1000);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      // The next start begins from the still mark, not an old phase.
      setT(null);
    };
  }, [on]);
  return on ? t : null;
}

/**
 * The Council mark alone: the Executive in the middle, its nine specialists
 * seated on a ring around it. The ring breaks around each seat (a mask, so the
 * mark needs no tile behind it and works in any `currentColor`).
 *
 * `consulting` plays the talking motion (lib/talkingMotion.ts) at a steady
 * level: the seats ripple out round the ring and the Executive in the middle
 * beats. Used while the Executive is working on a reply; with reduced motion
 * it is the still mark.
 */
export function CouncilMark({
  className = "",
  consulting = false,
}: {
  className?: string;
  consulting?: boolean;
}) {
  const maskId = `council-ring-${useId()}`;
  const t = useTalkClock(consulting);
  const mark = t === null ? null : talkingMark(WORKING_LEVEL, t);
  return (
    <svg
      viewBox="0 0 48 48"
      fill="currentColor"
      className={`${consulting ? "overflow-visible " : ""}${className}`}
      aria-hidden
    >
      <mask id={maskId} maskUnits="userSpaceOnUse" x="0" y="0" width="48" height="48">
        <rect width="48" height="48" fill="#fff" />
        {SEATS.map(([x, y], i) => (
          <circle key={`m${i}`} cx={x} cy={y} r="3.8" fill="#000" />
        ))}
      </mask>
      <circle
        cx="24"
        cy="24"
        r="14"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.2"
        opacity={mark ? mark.ring : 0.85}
        mask={`url(#${maskId})`}
      />
      {SEATS.map(([x, y], i) => {
        const s = mark?.seats[i] ?? { cx: x, cy: y, r: 2.9 };
        return <circle key={`s${i}`} cx={s.cx} cy={s.cy} r={s.r} />;
      })}
      <circle cx="24" cy="24" r={mark ? mark.core : 6} />
    </svg>
  );
}

interface BrandMarkProps {
  size?: BrandMarkSize;
  /** Play the talking motion, while the Executive is working on a reply. */
  consulting?: boolean;
}

export default function BrandMark({ size = "sm", consulting = false }: BrandMarkProps) {
  return (
    <div className={BOX_CLASSES[size]} aria-hidden>
      <CouncilMark className={MARK_CLASSES[size]} consulting={consulting} />
    </div>
  );
}
