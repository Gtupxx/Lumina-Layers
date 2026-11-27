"""Brush pixel paint must survive the native SVG vector generate path."""

from __future__ import annotations

import io
import json
import importlib
import inspect
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from api.app import create_app
from api.dependencies import get_file_registry, get_session_store, get_worker_pool
from api.file_registry import FileRegistry
from api.preview_cache_artifacts import hydrate_preview_cache
from api.routers.converter import generate as generate_router
from api.session_store import SessionStore
from api.workers import converter_workers
from core import material_lut_synthesis


_FIXTURE_SVG = Path(__file__).parent / "fixtures" / "svg_vector" / (
    "dynamic_material_lifecycle.svg"
)
_FIXTURE_MATERIALS = Path(__file__).parent / "fixtures" / (
    "dynamic_material_materials"
)
_MATERIALS = ["white", "red", "blue", "yellow"]
_EXPECTED_MAX_LAYERS = 7
_LAYER_HEIGHT_MM = 0.08
_BACKING_THICKNESS_MM = 1.2
_PAINT_HEX = "#0000ff"


class _InlineWorkerPool:
    """Execute production workers inline while retaining their call boundary."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def submit(self, function, *args, **kwargs):
        del kwargs
        self.calls.append(function.__name__)
        return function(*args)

    async def submit_timed(self, function, *args, timeout=None, **kwargs):
        del timeout, kwargs
        self.calls.append(function.__name__)
        return function(*args), {}


def _preview_form_data() -> dict[str, str]:
    return {
        "target_width_mm": "60",
        "color_mode": "4-Color (RYBW)",
        "modeling_mode": "vector",
        "quantize_colors": "32",
        "enable_cleanup": "false",
        "material_source": "material_archive",
        "selected_materials": json.dumps(_MATERIALS),
        "material_layer_count": str(_EXPECTED_MAX_LAYERS),
        "material_layer_height_mm": str(_LAYER_HEIGHT_MM),
        "material_backing_material_index": "0",
        "material_dynamic_layer_count_enabled": "true",
        "material_min_layer_count": "5",
        "material_max_layer_count": str(_EXPECTED_MAX_LAYERS),
        "material_delta_e00_tolerance": "0.5",
        "hue_weight": "0",
    }


def _generate_params() -> dict[str, object]:
    return {
        "lut_name": "__material_archive__",
        "target_width_mm": 60,
        "spacer_thick": _BACKING_THICKNESS_MM,
        "structure_mode": "Single-sided",
        "color_mode": "4-Color (RYBW)",
        "modeling_mode": "vector",
        "quantize_colors": 32,
        "enable_cleanup": False,
        "color_layers": _EXPECTED_MAX_LAYERS,
        "layer_height_mm": _LAYER_HEIGHT_MM,
        "material_backing_material_index": 0,
        "material_dynamic_layer_count_enabled": True,
        "material_min_layer_count": 5,
        "material_max_layer_count": _EXPECTED_MAX_LAYERS,
        "material_delta_e00_tolerance": 0.5,
        "hue_weight": 0,
        "use_cached_matched_rgb": True,
    }


def _pick_paint_pixel(matched_rgb: np.ndarray, mask_solid: np.ndarray) -> tuple[int, int]:
    """Return a solid pixel whose colour differs from the brush colour."""

    target = np.asarray([0, 0, 255], dtype=np.uint8)
    solid = np.asarray(mask_solid, dtype=bool)
    differing = solid & np.any(matched_rgb != target, axis=-1)
    ys, xs = np.nonzero(differing)
    assert len(ys) > 0, "fixture has no solid pixel to paint"
    mid = len(ys) // 2
    return int(xs[mid]), int(ys[mid])


def test_brush_paint_survives_vector_generate(monkeypatch) -> None:
    """A small brush patch becomes its own vector record on the 3MF path.

    Without pixel-level splitting the shape-level dominant-colour vote keeps
    the original fill, so the 2D preview looks updated while the exported 3MF
    does not. This drives the real SVG pipeline end to end.
    """

    app = create_app()
    store = SessionStore(ttl=1800)
    registry = FileRegistry()
    pool = _InlineWorkerPool()
    app.dependency_overrides[get_session_store] = lambda: store
    app.dependency_overrides[get_file_registry] = lambda: registry
    app.dependency_overrides[get_worker_pool] = lambda: pool
    client = TestClient(app, raise_server_exceptions=False)

    snapshots: list[dict[str, object]] = []
    vector_engine = importlib.import_module("core.vector_engine")
    vector_processor_class = vector_engine.VectorProcessor
    real_build_mesh = vector_processor_class.build_mesh

    def capture_build_mesh(processor, *args, **kwargs):
        analysis = kwargs.get("analysis")
        if analysis is None and args:
            analysis = args[0]
        assert analysis is not None
        scene = real_build_mesh(processor, *args, **kwargs)
        metrics = getattr(analysis, "matched_rgb_override_metrics", {}) or {}
        snapshots.append(
            {
                "shapes": [
                    {
                        "area": round(float(shape["geometry"].area), 4),
                        "recipe": tuple(int(v) for v in shape.get("recipe", [])),
                        "rgb": tuple(int(v) for v in shape.get("matched_rgb", ())),
                    }
                    for shape in analysis.matched_shapes
                ],
                "pixel_split_shape_count": int(
                    metrics.get("pixel_split_shape_count", 0)
                ),
                "scene_geometry_count": len(scene.geometry),
            }
        )
        return scene

    capture_build_mesh.__signature__ = inspect.signature(real_build_mesh)

    monkeypatch.setattr(
        material_lut_synthesis,
        "MATERIALS_DIR",
        str(_FIXTURE_MATERIALS),
    )
    monkeypatch.setattr(
        vector_processor_class,
        "build_mesh",
        capture_build_mesh,
    )
    monkeypatch.setattr(
        generate_router,
        "_record_material_archive_usage_safe",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        converter_workers,
        "_rasterize_tile_for_cover",
        lambda *_args, **_kwargs: None,
    )

    preview_response = client.post(
        "/api/convert/preview",
        files={
            "image": (
                _FIXTURE_SVG.name,
                io.BytesIO(_FIXTURE_SVG.read_bytes()),
                "image/svg+xml",
            ),
        },
        data=_preview_form_data(),
    )
    assert preview_response.status_code == 200, preview_response.text
    session_id = preview_response.json()["session_id"]

    cache = hydrate_preview_cache(store.get(session_id)["preview_cache"])
    matched_before = np.asarray(cache["matched_rgb"]).copy()
    paint_x, paint_y = _pick_paint_pixel(matched_before, cache["mask_solid"])
    untouched_rgb = tuple(int(v) for v in matched_before[paint_y, paint_x])

    baseline_response = client.post(
        "/api/convert/generate",
        json={"session_id": session_id, "params": _generate_params()},
    )
    assert baseline_response.status_code == 200, baseline_response.text
    assert len(snapshots) == 1
    baseline = snapshots[0]

    paint_response = client.post(
        "/api/convert/region-replace",
        json={
            "session_id": session_id,
            "replacement_color": _PAINT_HEX,
            "brush_radius": 3,
            "brush_strokes": [[{"x": paint_x, "y": paint_y}]],
        },
    )
    assert paint_response.status_code == 200, paint_response.text
    assert store.get(session_id)["pixel_paint_applied"] is True

    snapshots.clear()
    painted_response = client.post(
        "/api/convert/generate",
        json={"session_id": session_id, "params": _generate_params()},
    )
    assert painted_response.status_code == 200, painted_response.text
    assert len(snapshots) == 1
    painted = snapshots[0]

    assert painted["pixel_split_shape_count"] >= 1
    assert len(painted["shapes"]) > len(baseline["shapes"])

    baseline_signatures = {
        (shape["area"], shape["recipe"], shape["rgb"])
        for shape in baseline["shapes"]
    }
    carved = [
        shape
        for shape in painted["shapes"]
        if (shape["area"], shape["recipe"], shape["rgb"])
        not in baseline_signatures
    ]
    assert carved, "brush patch produced no new vector record"
    painted_cache = hydrate_preview_cache(store.get(session_id)["preview_cache"])
    painted_rgb = tuple(
        int(v) for v in painted_cache["matched_rgb"][paint_y, paint_x]
    )
    assert painted_rgb != untouched_rgb
    patch_records = [
        shape for shape in carved if shape["rgb"] == painted_rgb
    ]
    assert patch_records, "brush colour is missing from the split records"
    assert min(shape["area"] for shape in patch_records) < 1.0
    assert painted["scene_geometry_count"] >= baseline["scene_geometry_count"]

    download = client.get(painted_response.json()["download_url"])
    assert download.status_code == 200
    assert download.content.startswith(b"PK")
