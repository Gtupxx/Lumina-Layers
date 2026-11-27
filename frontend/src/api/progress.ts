/** Client-side polling for backend conversion progress. */

import apiClient from "./client";

export const PROGRESS_HEADER = "X-Lumina-Progress-Id";

export type ConversionProgressStatus = "pending" | "running" | "done" | "failed";

export interface ConversionProgressItem {
  index: number;
  label: string;
  value: number;
  stage: string;
  desc: string;
  status: ConversionProgressStatus;
}

export interface ConversionProgressSnapshot {
  progress_id: string;
  kind: "single" | "batch";
  total: number;
  completed: number;
  failed: number;
  value: number;
  stage: string;
  desc: string;
  items: ConversionProgressItem[];
  finished: boolean;
  elapsed_seconds: number;
}

export function createProgressId(): string {
  const cryptoObject = globalThis.crypto;
  if (cryptoObject && typeof cryptoObject.randomUUID === "function") {
    return cryptoObject.randomUUID();
  }
  return `p-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function progressHeaders(progressId: string): Record<string, string> {
  return { [PROGRESS_HEADER]: progressId };
}

export interface ProgressPollerOptions {
  progressId: string;
  onUpdate: (snapshot: ConversionProgressSnapshot) => void;
  intervalMs?: number;
  signal?: AbortSignal;
}

export interface ProgressPollerHandle {
  stop: () => void;
}

/**
 * Poll the backend snapshot until stopped or the request signal aborts.
 * Errors are swallowed: progress is advisory telemetry, never a hard failure.
 */
export function startProgressPoller(
  options: ProgressPollerOptions,
): ProgressPollerHandle {
  const interval = Math.max(150, options.intervalMs ?? 400);
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const stop = () => {
    stopped = true;
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const schedule = () => {
    if (stopped) return;
    timer = setTimeout(poll, interval);
  };

  const poll = async () => {
    if (stopped) return;
    if (options.signal?.aborted) {
      stop();
      return;
    }
    try {
      const { data } = await apiClient.get<ConversionProgressSnapshot>(
        `/convert/progress/${encodeURIComponent(options.progressId)}`,
        { timeout: 5000, suppressClientLog: true, suppressErrorTicket: true },
      );
      if (!stopped) options.onUpdate(data);
    } catch {
      // 404 before the session registers, or a transient network hiccup.
    }
    schedule();
  };

  void poll();
  if (options.signal) {
    options.signal.addEventListener("abort", stop, { once: true });
  }

  return {
    stop: () => {
      options.signal?.removeEventListener("abort", stop);
      stop();
    },
  };
}
