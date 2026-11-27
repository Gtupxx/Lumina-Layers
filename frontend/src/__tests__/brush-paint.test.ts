import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/converter", async () => {
  const actual = await vi.importActual<typeof import("../api/converter")>("../api/converter");
  return {
    ...actual,
    mutateEditorSelection: vi.fn(),
    regionReplace: vi.fn(),
    regionReplaceBrush: vi.fn(),
  };
});

import { DEFAULT_STATE, useConverterStore } from "../stores/converter";
import type { SelectionDocument } from "../stores/converter";
import { regionReplaceBrush } from "../api/converter";

const regionReplaceBrushMock = vi.mocked(regionReplaceBrush);

function selectionDocument(): SelectionDocument {
  return {
    selection_revision: 3,
    content_revision: 4,
    selected_pixel_count: 6,
    selected_component_count: 1,
    selected_color_hexes: ["#ff0000"],
    region_ids: ["__editor_selection__:3"],
    components: [],
    contours: [],
    can_undo: true,
    can_redo: false,
  };
}

function brushResponse() {
  return {
    preview_url: "/api/files/preview-brush.png",
    preview_glb_url: null,
    color_contours: null,
    message: "Region color replaced successfully",
    selection: selectionDocument(),
  };
}

describe("applyBrushPaint", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useConverterStore.setState({ ...DEFAULT_STATE, sessionId: "s1" });
  });

  it("submits painted strokes with the chosen colour and image radius", async () => {
    regionReplaceBrushMock.mockResolvedValue(brushResponse() as never);

    const strokes = [
      [{ x: 1, y: 2 }, { x: 3, y: 4 }],
      [{ x: 10, y: 10 }],
    ];
    const applied = await useConverterStore.getState().applyBrushPaint(
      "ff0000",
      strokes,
      5,
    );

    expect(applied).toBe(true);
    expect(regionReplaceBrushMock).toHaveBeenCalledTimes(1);
    const [sessionId, color, sentStrokes, radius] =
      regionReplaceBrushMock.mock.calls[0];
    expect(sessionId).toBe("s1");
    expect(color).toBe("#ff0000");
    expect(sentStrokes).toEqual(strokes);
    expect(radius).toBe(5);
    expect(useConverterStore.getState().previewImageUrl).toBe(
      "/api/files/preview-brush.png",
    );
    expect(useConverterStore.getState().regionReplacementCount).toBe(1);
  });

  it("skips empty strokes without calling the backend", async () => {
    const applied = await useConverterStore.getState().applyBrushPaint(
      "ff0000",
      [[], []],
      5,
    );

    expect(applied).toBe(false);
    expect(regionReplaceBrushMock).not.toHaveBeenCalled();
  });

  it("keeps the error message when the backend rejects the paint", async () => {
    regionReplaceBrushMock.mockRejectedValue(new Error("brush failed"));

    const applied = await useConverterStore.getState().applyBrushPaint(
      "ff0000",
      [[{ x: 1, y: 1 }]],
      2,
    );

    expect(applied).toBe(false);
    expect(useConverterStore.getState().replacePreviewLoading).toBe(false);
    expect(useConverterStore.getState().error).toBeTruthy();
  });
});
