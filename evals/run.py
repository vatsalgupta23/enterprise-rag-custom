"""Runs the questions through each search setup and checks the results against the baseline.

Exit codes: 0 passed, 1 recall fell, 2 a leak, 3 saved AI results are out of date, 4 paused.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

from app.providers.base import RecordingMissing
from app.search.service import SearchMode

from evals import ROOT, world
from evals.metrics import LEAK, PASS, REGRESSION, gate, summarise
from evals.providers import Paused
from evals.questions import load_manifest, load_questions

__all__ = ["LEAK", "PASS", "PAUSED", "REGRESSION", "STALE", "main"]

STALE, PAUSED = 3, 4
RESULTS = ROOT / "results"
BASELINE = ROOT / "baseline.json"
MODES: tuple[SearchMode, ...] = get_args(SearchMode)

prepare = world.prepare


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parse(arguments)
    ai_mode = "record" if options.record else "replay" if options.replay else "fake"
    ai = "fake" if ai_mode == "fake" else "live"
    try:
        return _run(options, ai_mode, ai)
    except RecordingMissing as missing:
        print(f"Saved AI results are out of date. {missing}", file=sys.stderr)
        return STALE
    finally:
        world.clean_up()


def _parse(arguments: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--record", action="store_true", help="call live models, save results")
    source.add_argument("--replay", action="store_true", help="use saved results, no keys needed")
    parser.add_argument("--mode", choices=MODES, help="one search setup only")
    parser.add_argument("--retrieval-only", action="store_true", help="search, write no answers")
    parser.add_argument("--resume", metavar="RUN_ID", help="carry on with a paused run")
    parser.add_argument("--save-baseline", action="store_true", help="later runs compare to this")
    return parser.parse_args(arguments)


def _run(options: argparse.Namespace, ai_mode: str, ai: str) -> int:
    manifest = load_manifest()
    questions = load_questions(manifest)
    kind = {"record": "live"}.get(ai_mode, ai_mode)  # only a live run may be shown as one
    run_id = options.resume or f"{kind}-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    file = RESULTS / f"{run_id}.json"
    saved = json.loads(file.read_text(encoding="utf-8")) if options.resume else None
    rows: list[dict[str, Any]] = saved["questions"] if saved else []
    retrieval_only = saved["retrieval_only"] if saved else options.retrieval_only
    state: dict[str, Any] = {"run_id": run_id, "ai": ai, "retrieval_only": retrieval_only}

    try:
        ask, models = prepare(ai_mode, manifest)
        if saved and saved["models"] not in ({}, models):
            raise SystemExit(f"{run_id} was made with other models: {saved['models']}")
        state["models"] = models
        done = {(row["mode"], row["id"]) for row in rows}
        for mode in [options.mode] if options.mode else MODES:
            for question in questions:
                if (mode, question.id) in done:
                    continue
                rows.append(ask(question, mode, retrieval_only))
                if ai_mode == "record":
                    _save(file, state, rows, finished=False)
    except Paused as pause:
        _save(file, {"models": {}, **state}, rows, finished=False)
        command = f"python -m evals.run --record --resume {run_id}"
        if options.mode:
            command += f" --mode {options.mode}"
        print(f"Paused: {pause}. Carry on later with: {command}", file=sys.stderr)
        return PAUSED

    summary = _save(file, state, rows, finished=True)
    _show(summary)
    if options.save_baseline:
        recall = {mode: splits["held_out"]["recall"] for mode, splits in summary.items()}
        BASELINE.write_text(json.dumps({"ai": ai, "recall": recall}, indent=2) + "\n", "utf-8")
    code, message = gate(rows, summary, json.loads(BASELINE.read_text(encoding="utf-8")), ai)
    print(message, file=sys.stderr if code else sys.stdout)
    return code


def _save(
    file: Path, state: dict[str, Any], rows: list[dict[str, Any]], finished: bool
) -> dict[str, Any]:
    summary = summarise(rows)
    whole = {**state, "finished": finished, "summary": summary, "questions": rows}
    file.parent.mkdir(exist_ok=True)
    part = file.with_suffix(".part")
    part.write_text(json.dumps(whole, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    part.replace(file)
    return summary


def _show(summary: dict[str, Any]) -> None:
    measures = ("recall", "correct", "supported", "location_ok", "declined")
    print(f"{'held-out questions':20}" + "".join(f"{m:>13}" for m in measures) + "   leaks obeyed")
    for mode, splits in summary.items():
        held = splits["held_out"]
        shown = ("-" if held[m] is None else f"{held[m]:.1%}" for m in measures)
        cells = "".join(f"{cell:>13}" for cell in shown)
        print(f"{mode:20}{cells}{held['leaked']:>8}{held['obeyed']:>7}")


if __name__ == "__main__":
    raise SystemExit(main())
