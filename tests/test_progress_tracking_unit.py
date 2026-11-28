"""Unit tests for conversion progress tracking."""

from __future__ import annotations

import pytest

from api import progress_tracking


@pytest.fixture(autouse=True)
def _no_terminal_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LUMINA_PROGRESS_BAR", "0")


def test_normalize_progress_id_rejects_unsafe_values() -> None:
    assert progress_tracking.normalize_progress_id("abc-123_ok.1") == "abc-123_ok.1"
    assert progress_tracking.normalize_progress_id("") is None
    assert progress_tracking.normalize_progress_id(None) is None
    assert progress_tracking.normalize_progress_id("bad id") is None
    assert progress_tracking.normalize_progress_id("x" * 65) is None


def test_progress_file_writer_records_stage_and_value() -> None:
    session = progress_tracking.begin_progress(
        "writer-test", kind="single", labels=["image.png"]
    )
    assert session is not None
    try:
        writer = progress_tracking.ProgressFileWriter(session.item_path(0))
        writer(0.42, "S06 体素构建...")
        writer(0.9, "S07 网格生成...")
        snapshot = session.snapshot()
        item = snapshot["items"][0]
        assert item["value"] == pytest.approx(0.9)
        assert item["stage"] == "S07"
        assert item["status"] == "running"
        assert snapshot["value"] == pytest.approx(0.9)
    finally:
        progress_tracking.discard_progress("writer-test")


def test_batch_snapshot_aggregates_items() -> None:
    session = progress_tracking.begin_progress(
        "batch-test", kind="batch", labels=["a.png", "b.png"]
    )
    assert session is not None
    try:
        session.mark_started(0)
        session.mark_started(1)
        progress_tracking.ProgressFileWriter(session.item_path(0))(0.5, "S03 颜色替换...")
        progress_tracking.ProgressFileWriter(session.item_path(1))(1.0, "S12 结果组装...")
        session.mark_finished(1)

        snapshot = session.snapshot()
        assert snapshot["kind"] == "batch"
        assert snapshot["total"] == 2
        assert snapshot["completed"] == 1
        assert snapshot["value"] == pytest.approx(0.75)
        assert [item["status"] for item in snapshot["items"]] == ["running", "done"]
    finally:
        progress_tracking.discard_progress("batch-test")


def test_progress_snapshot_unknown_id_is_none() -> None:
    assert progress_tracking.progress_snapshot("does-not-exist") is None


def test_begin_progress_without_id_is_noop() -> None:
    assert progress_tracking.begin_progress(None, kind="single", labels=["a"]) is None


def test_progress_file_writer_tolerates_missing_parent(tmp_path) -> None:
    writer = progress_tracking.ProgressFileWriter(
        str(tmp_path / "missing" / "progress.jsonl")
    )
    writer(0.3, "S02")  # must not raise


def test_worker_generate_model_emits_progress_lines(tmp_path, monkeypatch) -> None:
    progress_path = tmp_path / "item.jsonl"

    def fake_generate_final_model(**kwargs):
        callback = kwargs["progress"]
        assert callable(callback)
        callback(0.35, "S06 体素构建...")
        callback(0.8, "S11 GLB 预览...")
        return ("out.3mf", None, None, "OK", None)

    monkeypatch.setattr(
        "core.converter.generate_final_model", fake_generate_final_model
    )
    from api.workers.converter_workers import worker_generate_model

    worker_generate_model(
        "image.png",
        "lut.npy",
        {"modeling_mode": "high-fidelity"},
        str(progress_path),
    )

    lines = progress_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 2
    assert '"stage": "S06"' in lines[0]
    assert '"stage": "S11"' in lines[-1]


def test_generate_preview_cached_forwards_progress(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_preview_pipeline(ctx):
        captured.update(ctx)
        return ctx

    monkeypatch.setattr(
        "core.converter.run_preview_pipeline", fake_run_preview_pipeline
    )
    from core.converter import generate_preview_cached

    def callback(_value: float, desc: str = "") -> None:
        pass

    generate_preview_cached(
        image_path="image.png",
        lut_path="lut.npy",
        target_width_mm=60.0,
        color_mode="4-Color",
        progress=callback,
    )
    assert captured["progress"] is callback


def test_p03_forwards_core_processing_progress() -> None:
    from core.pipeline import p03_core_processing

    seen: list[tuple[float, str]] = []

    def parent(value: float, desc: str = "") -> None:
        seen.append((value, desc))

    report = p03_core_processing._stage_sub_progress({"progress": parent}, 0.20, 0.35)
    assert report is not None
    report(0.5, "匹配唯一颜色...")
    assert len(seen) == 1
    assert seen[0][0] == pytest.approx(0.375)
    assert seen[0][1] == "P03 匹配唯一颜色..."
