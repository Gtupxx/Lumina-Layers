/** Shared lifecycle for the conversion progress bar and its polling session. */

import { createProgressId, startProgressPoller } from "../../api/progress";
import type { ConversionProgressSnapshot } from "../../api/progress";
import type { ConverterState } from "./types";

export type ConversionProgressScope = "preview" | "generate" | "batch";

/** A long conversion must not be replaced by an automatic preview refresh. */
const SCOPE_PRIORITY: Record<ConversionProgressScope, number> = {
  preview: 1,
  generate: 2,
  batch: 2,
};

interface ProgressOwnerState {
  conversionProgress: ConversionProgressSnapshot | null;
  conversionProgressStartedAt: number | null;
  conversionProgressId: string | null;
  conversionProgressPriority: number;
}

type SetProgress = (partial: Partial<ConverterState>) => void;
type GetProgress = () => ConverterState;

export function startConversionProgress(
  set: SetProgress,
  get: GetProgress,
  scope: ConversionProgressScope,
  signal?: AbortSignal,
): { progressId: string; stop: () => void; ownsBar: boolean } {
  const progressId = createProgressId();
  const priority = SCOPE_PRIORITY[scope];
  if (get().conversionProgressPriority > priority) {
    // A generation/batch already owns the bar; stay silent instead of
    // flickering the user with a short preview session.
    return { progressId, stop: () => {}, ownsBar: false };
  }

  const kind = scope === "batch" ? "batch" : "single";
  const owner: ProgressOwnerState = {
    conversionProgress: null,
    conversionProgressStartedAt: Date.now(),
    conversionProgressId: progressId,
    conversionProgressPriority: priority,
  };
  set(owner);
  const poller = startProgressPoller({
    progressId,
    signal,
    onUpdate: (snapshot) => {
      const state = get();
      if (state.conversionProgressId !== progressId) return;
      if (snapshot.kind !== kind) return;
      set({ conversionProgress: snapshot });
    },
  });
  return {
    progressId,
    ownsBar: true,
    stop: () => {
      poller.stop();
      if (get().conversionProgressId !== progressId) return;
      set({
        conversionProgress: null,
        conversionProgressId: null,
        conversionProgressPriority: 0,
      });
    },
  };
}
