import type {
  ConversionProgressItem,
  ConversionProgressSnapshot,
} from "../../api/progress";
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n/context";

const STAGE_KEYS: Record<string, string> = {
  S01: "pipeline_stage_s01",
  S02: "pipeline_stage_s02",
  S03: "pipeline_stage_s03",
  S04: "pipeline_stage_s04",
  S05: "pipeline_stage_s05",
  S06: "pipeline_stage_s06",
  S07: "pipeline_stage_s07",
  S08: "pipeline_stage_s08",
  S09: "pipeline_stage_s09",
  S10: "pipeline_stage_s10",
  S11: "pipeline_stage_s11",
  S12: "pipeline_stage_s12",
  P01: "pipeline_stage_p01",
  P02: "pipeline_stage_p02",
  P03: "pipeline_stage_p03",
  P04: "pipeline_stage_p04",
  P05: "pipeline_stage_p05",
  P06: "pipeline_stage_p06",
};

interface ConversionProgressBarProps {
  snapshot: ConversionProgressSnapshot | null;
  active: boolean;
  batchMode?: boolean;
  /** Client timestamp (ms) when polling started, used before the first snapshot. */
  startedAt?: number | null;
}

function clampPercent(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(100, Math.max(0, Math.round(value * 100)));
}

const VISIBLE_ITEM_LIMIT = 6;

export default function ConversionProgressBar({
  snapshot,
  active,
  batchMode = false,
  startedAt = null,
}: ConversionProgressBarProps) {
  const { t } = useI18n();
  const [nowMs, setNowMs] = useState(() => Date.now());
  const elapsedAnchorRef = useRef<{ key: string; seconds: number; at: number } | null>(
    null,
  );
  const lastSnapshotRef = useRef<ConversionProgressSnapshot | null>(null);
  const operationKey = startedAt != null
    ? `start:${startedAt}`
    : snapshot?.progress_id ?? "";

  // Anchor the backend elapsed time to a client clock so the displayed duration
  // keeps ticking even when polling stalls.
  if (!active) {
    elapsedAnchorRef.current = null;
    lastSnapshotRef.current = null;
  } else if (snapshot && snapshot !== lastSnapshotRef.current) {
    lastSnapshotRef.current = snapshot;
    if (operationKey) {
      elapsedAnchorRef.current = {
        key: operationKey,
        seconds: snapshot.elapsed_seconds,
        at: Date.now(),
      };
    }
  }
  if (elapsedAnchorRef.current && elapsedAnchorRef.current.key !== operationKey) {
    elapsedAnchorRef.current = null;
  }

  useEffect(() => {
    if (!active) return;
    setNowMs(Date.now());
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);

  if (!active) {
    return null;
  }

  const stageLabel = (item: ConversionProgressItem | undefined): string => {
    if (!item) return t("conversion_progress_starting");
    const key = STAGE_KEYS[item.stage];
    if (key) return t(key);
    return item.desc || t("conversion_progress_starting");
  };

  const overallPercent = snapshot ? clampPercent(snapshot.value) : 0;
  const formatDuration = (seconds: number): string => {
    const total = Math.max(0, Math.round(seconds));
    if (total < 60) {
      return t("conversion_progress_duration_seconds").replace(
        "{n}",
        String(total),
      );
    }
    return t("conversion_progress_duration_minutes")
      .replace("{m}", String(Math.floor(total / 60)))
      .replace("{s}", String(total % 60));
  };
  const elapsedAnchor = elapsedAnchorRef.current;
  const elapsedSeconds = snapshot && elapsedAnchor?.key === operationKey
    ? elapsedAnchor.seconds + Math.max(0, nowMs - elapsedAnchor.at) / 1000
    : snapshot
      ? snapshot.elapsed_seconds
      : startedAt != null
        ? Math.max(0, (nowMs - startedAt) / 1000)
        : null;
  const timeLabel = elapsedSeconds != null
    ? t("conversion_progress_elapsed").replace(
      "{time}",
      formatDuration(elapsedSeconds),
    )
    : null;
  const title = batchMode && snapshot
    ? t("conversion_progress_batch")
      .replace("{completed}", String(snapshot.completed))
      .replace("{total}", String(snapshot.total))
    : stageLabel(snapshot?.items?.[0]);

  const items = snapshot?.items ?? [];
  const ordered = [
    ...items.filter((item) => item.status === "running"),
    ...items.filter((item) => item.status === "pending"),
    ...items.filter((item) => item.status === "failed"),
    ...items.filter((item) => item.status === "done"),
  ].slice(0, VISIBLE_ITEM_LIMIT);

  return (
    <div
      className="flex flex-col gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-300"
      aria-live="polite"
    >
      <div className="flex items-center justify-between gap-3">
        <span className="truncate font-medium text-slate-700 dark:text-slate-200">
          {title}
        </span>
        <div className="flex shrink-0 items-center gap-2">
          <span className="tabular-nums text-slate-500 dark:text-slate-400">
            {snapshot ? `${overallPercent}%` : "…"}
          </span>
          {timeLabel && (
            <span className="tabular-nums text-slate-500 dark:text-slate-400">
              {timeLabel}
            </span>
          )}
        </div>
      </div>
      <div
        aria-valuemax={100}
        aria-valuemin={0}
        aria-valuenow={overallPercent}
        className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700"
        role="progressbar"
      >
        <div
          className={[
            "relative h-full overflow-hidden rounded-full bg-blue-500 transition-[width] duration-300",
            snapshot ? "" : "animate-pulse w-1/3",
          ].join(" ")}
          style={snapshot ? { width: `${overallPercent}%` } : undefined}
        >
          {snapshot && !snapshot.finished && (
            <span className="conversion-progress-sweep pointer-events-none absolute inset-y-0 left-0 w-1/3" />
          )}
        </div>
      </div>

      {batchMode && ordered.length > 0 && (
        <ul className="flex flex-col gap-1">
          {ordered.map((item) => {
            const itemPercent = item.status === "done"
              ? 100
              : clampPercent(item.value);
            const statusLabel = item.status === "pending"
              ? t("conversion_progress_item_pending")
              : item.status === "failed"
                ? t("conversion_progress_item_failed")
                : null;
            return (
              <li
                key={`${item.index}-${item.label}`}
                className="flex items-center gap-2"
              >
                <span className="w-32 shrink-0 truncate" title={item.label}>
                  {item.label}
                </span>
                <span className="h-1 flex-1 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700">
                  <span
                    className={[
                      "block h-full rounded-full transition-[width] duration-300",
                      item.status === "failed" ? "bg-red-500" : "bg-blue-400",
                    ].join(" ")}
                    style={{ width: `${itemPercent}%` }}
                  />
                </span>
                <span className="w-10 shrink-0 text-right tabular-nums text-slate-500 dark:text-slate-400">
                  {statusLabel ?? `${itemPercent}%`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
