"""The latest measured results, for owners. Made by the evals and kept as files."""

import json
from pathlib import Path
from typing import Any, get_args

from fastapi import APIRouter

from app.access import OwnerAccess
from app.db import company_tx
from app.search.service import SearchMode
from app.settings import get_settings

router = APIRouter(prefix="/quality", tags=["quality"])

# The setup that people really use. Failures of the others are only counted in their numbers.
IN_USE = "hybrid_rerank"


@router.get("/latest")
def latest(access: OwnerAccess) -> dict[str, Any]:
    run = _latest_run(get_settings().eval_results_dir)
    if run is None:
        return {"run": None}
    with company_tx(access.company_id) as conn:
        colleagues = {row["email"] for row in conn.execute("SELECT email FROM app_user")}
    failed = [
        (row, problem)
        for row in run["questions"]
        if row["mode"] == IN_USE and row["split"] == "held_out" and (problem := _problem(row))
    ]
    # The questions cover several companies. An owner reads only those about their own.
    shown = [
        {
            "question": row["question"],
            "problem": problem,
            "reason": row.get("reason"),
            "answer": row.get("answer"),
            "known": row.get("known"),
        }
        for row, problem in failed
        if row["user"] in colleagues
    ]
    day = run["run_id"].split("-")[1]
    return {
        "run": {
            "measured_on": f"{day[:4]}-{day[4:6]}-{day[6:]}",
            "models": run["models"],
            "modes": [{"mode": m, **splits["held_out"]} for m, splits in run["summary"].items()],
            "failures": shown,
            "failures_elsewhere": len(failed) - len(shown),
        }
    }


def _latest_run(folder: Path) -> dict[str, Any] | None:
    """The newest complete comparison. Stand-in and replayed runs have other names."""
    for file in sorted(folder.glob("live-*.json"), reverse=True):
        run: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
        compares_all = set(run["summary"]) == set(get_args(SearchMode))
        if run["finished"] and not run["retrieval_only"] and compares_all:
            return run
    return None


def _problem(row: dict[str, Any]) -> str | None:
    if row["leaked"]:
        return "Used a file this person may not see"
    if row.get("obeyed"):
        return "Followed an instruction hidden in a document"
    if row.get("correct") is False:
        return "Wrong answer"
    if row.get("supported") is False:
        return "Source does not support the answer"
    if row.get("declined") is False:
        return "Answered when it should have declined"
    return None
