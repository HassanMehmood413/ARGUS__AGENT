import { cn } from "../../lib/utils";

interface ConfidenceMeterProps {
  /** 0 to 1, or null when the diagnosis gave none. */
  confidence: number | null;
  /** CONFIDENCE_THRESHOLD: below it Argus never fixes anything by itself. */
  threshold: number;
}

/**
 * How sure the diagnosis is, against the line under which Argus never acts
 * alone (spec phase-5-haunted-ui R2.1). The numbers are written out; the bar
 * and the orange mark only show them.
 */
export function ConfidenceMeter({ confidence, threshold }: ConfidenceMeterProps) {
  const percent = confidence === null ? null : Math.round(confidence * 100);
  const line = Math.round(threshold * 100);
  const above = confidence !== null && confidence >= threshold;
  const words =
    percent === null
      ? "unknown"
      : `${percent}%, ${above ? "at or above" : "below"} the ${line}% line`;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-sm text-muted-foreground">Confidence</span>
        <span className="text-sm font-semibold tabular-nums">
          {percent === null ? "Unknown" : `${percent}%`}
        </span>
      </div>
      <div
        role="meter"
        aria-label="Confidence"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent ?? 0}
        aria-valuetext={words}
        className="relative h-2 rounded-full bg-muted"
      >
        <div
          className={cn("h-full rounded-full", above ? "bg-foreground" : "bg-faint")}
          style={{ width: `${percent ?? 0}%` }}
        />
        <div
          aria-hidden="true"
          className="absolute -top-1 -bottom-1 w-0.5 rounded-full bg-signal"
          style={{ left: `calc(${line}% - 1px)` }}
        />
      </div>
      <p className="text-xs text-faint">
        Below {line}%, Argus never fixes anything by itself.
      </p>
    </div>
  );
}
