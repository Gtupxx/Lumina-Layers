import { describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import ConversionProgressBar from "../ui/ConversionProgressBar";
import { I18nProvider } from "../../i18n/context";
import type { ConversionProgressSnapshot } from "../../api/progress";

function singleSnapshot(): ConversionProgressSnapshot {
  return {
    progress_id: "p1",
    kind: "single",
    total: 1,
    completed: 0,
    failed: 0,
    value: 0.42,
    stage: "S06",
    desc: "S06 执行中...",
    items: [
      {
        index: 0,
        label: "poster.png",
        value: 0.42,
        stage: "S06",
        desc: "S06 执行中...",
        status: "running",
      },
    ],
    finished: false,
    elapsed_seconds: 1.2,
  };
}

function batchSnapshot(): ConversionProgressSnapshot {
  return {
    progress_id: "p2",
    kind: "batch",
    total: 2,
    completed: 1,
    failed: 0,
    value: 0.6,
    stage: "S07",
    desc: "S07 执行中...",
    items: [
      {
        index: 0,
        label: "a.png",
        value: 1,
        stage: "S12",
        desc: "完成",
        status: "done",
      },
      {
        index: 1,
        label: "b.png",
        value: 0.35,
        stage: "S07",
        desc: "S07 执行中...",
        status: "running",
      },
    ],
    finished: false,
    elapsed_seconds: 3.4,
  };
}

function renderBar(
  snapshot: ConversionProgressSnapshot | null,
  active: boolean,
  batchMode = false,
  startedAt: number | null = null,
) {
  return render(
    <I18nProvider>
      <ConversionProgressBar
        snapshot={snapshot}
        active={active}
        batchMode={batchMode}
        startedAt={startedAt}
      />
    </I18nProvider>,
  );
}

describe("ConversionProgressBar", () => {
  it("renders nothing when inactive", () => {
    const { container } = renderBar(singleSnapshot(), false);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the single-image stage and percentage", () => {
    renderBar(singleSnapshot(), true);
    const bar = screen.getByRole("progressbar");
    expect(bar).toHaveAttribute("aria-valuenow", "42");
    expect(screen.getByText("42%")).toBeInTheDocument();
    expect(screen.getByText("体素构建")).toBeInTheDocument();
  });

  it("keeps a secondary per-image bar for batch processing", () => {
    renderBar(batchSnapshot(), true, true);
    expect(screen.getByText("批量处理 1/2")).toBeInTheDocument();
    expect(screen.getByText("a.png")).toBeInTheDocument();
    expect(screen.getByText("b.png")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "60");
  });

  it("shows the elapsed duration from the latest snapshot", () => {
    renderBar(singleSnapshot(), true);
    expect(screen.getByText("已用时 1 秒")).toBeInTheDocument();
  });

  it("counts the elapsed duration between snapshots", () => {
    vi.useFakeTimers();
    try {
      renderBar({ ...singleSnapshot(), elapsed_seconds: 12 }, true);
      expect(screen.getByText("已用时 12 秒")).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(3000);
      });
      expect(screen.getByText("已用时 15 秒")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("counts elapsed time before the first snapshot arrives", () => {
    vi.useFakeTimers();
    try {
      const startedAt = Date.now() - 5000;
      renderBar(null, true, false, startedAt);
      expect(screen.getByText("已用时 5 秒")).toBeInTheDocument();
      expect(screen.getByText("正在启动处理…")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
