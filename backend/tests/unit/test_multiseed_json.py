"""Task 8.7: eval/multiseed.py also writes the JSON the Evaluation page reads."""

import json
from pathlib import Path
from typing import Any

import evalpath  # noqa: F401
import pytest
from multiseed_helpers import meta, seed_result, tot

STAT_KEYS = {"mean", "spread", "min", "max", "n", "per_seed"}


def _report(heldout: bool = True) -> dict[str, Any]:
    from multiseed import render_report_json  # type: ignore[import-not-found]

    dev = [
        seed_result(1, mm={"current": tot(3, 4)}, bl={"current": tot(2, 4)}),
        seed_result(2, mm={"current": tot(4, 4)}, bl={"current": tot(1, 4)}),
    ]
    held = [seed_result(9, group="heldout")] if heldout else []
    return json.loads(render_report_json(dev, held, meta()))


def _check_group(group: dict[str, Any]) -> None:
    assert isinstance(group["seeds"], list) and group["seeds"]
    for system in ("memorymesh", "baseline"):
        cats = group["qa"][system]
        assert cats["overall"] is not None
        for stat in (c for c in cats.values() if c is not None):  # unanswered categories: null
            assert STAT_KEYS <= stat.keys()
            assert 0 <= stat["min"] <= stat["mean"] <= stat["max"] <= 1
            assert stat["spread"] >= 0
        assert isinstance(group["errored"][system], int)
    dm = group["decision_match"]
    assert "overall" in dm and STAT_KEYS <= dm["overall"].keys()


@pytest.mark.case("EVAL-REPORT-JSON-SCHEMA")
def test_report_json_has_the_shape_the_ui_reads() -> None:
    rep = _report()
    assert rep["schema_version"] == 1
    assert [s["id"] for s in rep["systems"]] == ["memorymesh", "baseline"]
    assert all(s["label"] for s in rep["systems"])
    assert rep["categories"][-1] != "overall" and "current" in rep["categories"]
    for key in ("freeze_commit", "frozen", "llm_model", "embed_model", "reproduce"):
        assert key in rep["method"]
    assert rep["notes"] == meta()["notes"]
    _check_group(rep["groups"]["dev"])
    _check_group(rep["groups"]["heldout"])
    mm = rep["groups"]["dev"]["qa"]["memorymesh"]["current"]
    assert mm["mean"] == pytest.approx(0.875) and mm["per_seed"] == [[3, 4], [4, 4]]
    assert mm["n"] == 2


@pytest.mark.case("EVAL-REPORT-JSON-SCHEMA")
def test_heldout_is_null_until_it_has_been_run() -> None:
    assert _report(heldout=False)["groups"]["heldout"] is None


@pytest.mark.case("EVAL-REPORT-JSON-SCHEMA")
def test_a_category_nobody_answered_is_null_not_zero() -> None:
    from multiseed import render_report_json  # type: ignore[import-not-found]

    dev = [seed_result(1, mm={"current": tot(0, 0, errored=2)}, bl={"current": tot(1, 1)})]
    rep = json.loads(render_report_json(dev, [], meta()))
    assert rep["groups"]["dev"]["qa"]["memorymesh"]["current"] is None


@pytest.mark.case("EVAL-REPORT-JSON-SCHEMA")
def test_main_writes_the_json_next_to_the_markdown(tmp_path: Path) -> None:
    from multiseed import json_path  # type: ignore[import-not-found]

    assert json_path(tmp_path / "results_multiseed.md") == tmp_path / "results_multiseed.json"
