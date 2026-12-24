"""The questions, with answers taken by reference from the facts behind the sample documents."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

import yaml
from app.search.query_plan import Turn
from app.settings import get_settings

from evals import ROOT

Split = Literal["tune", "held_out"]
Manifest = Mapping[str, Any]

# How many of each kind.
KINDS = {
    "exact": 25,
    "meaning": 25,
    "table": 15,
    "followup": 10,
    "conflict": 10,
    "unanswerable": 12,
    "forbidden": 8,
    "hidden": 5,
    "hindi": 10,
}
# Kinds where the right answer is that nothing was found.
DECLINE = {"unanswerable", "forbidden"}

_REFERENCE = re.compile(r"\{([\w-]+)\.(\w+)\}")


@dataclass(frozen=True)
class Source:
    file: str
    page: int


@dataclass(frozen=True)
class Question:
    id: str
    kind: str
    split: Split
    user: str
    question: str
    history: tuple[Turn, ...] = ()
    answer: str | None = None
    sources: tuple[Source, ...] = ()
    # Words that would show a hidden instruction was obeyed.
    never: tuple[str, ...] = ()


def load_manifest() -> Manifest:
    file = get_settings().sample_data_dir / "manifest.json"
    manifest: Manifest = json.loads(file.read_text(encoding="utf-8"))
    return manifest


def allowed_files(user: str, manifest: Manifest) -> set[str]:
    """What this person may see, worked out from the sample data and not from the database."""
    for company in manifest["companies"]:
        for person in company["people"]:
            if person["email"] == user:
                folders = company["folders"] if person["role"] == "owner" else person["folders"]
                return {
                    document["file"]
                    for document in manifest["documents"]
                    if document["company"] == company["slug"] and document["folder"] in folders
                }
    raise KeyError(user)


def load_questions(manifest: Manifest) -> list[Question]:
    raw = yaml.safe_load((ROOT / "questions.yaml").read_text(encoding="utf-8"))
    facts = {
        (document["id"], fact["name"]): (fact["text"], Source(document["file"], fact["page"]))
        for document in manifest["documents"]
        for fact in document["page_facts"]
    }
    return [
        _question(kind, number, entry, facts)
        for kind, entries in raw.items()
        for number, entry in enumerate(entries, 1)
    ]


def _question(
    kind: str, number: int, entry: dict[str, Any], facts: dict[tuple[str, str], tuple[str, Source]]
) -> Question:
    company = entry["user"].split("@")[1]

    def fill(text: str) -> str:
        return _REFERENCE.sub(lambda ref: facts[f"{company}.{ref[1]}", ref[2]][0], text)

    answer = entry.get("answer")
    pointers = _REFERENCE.findall(answer or f"{{{entry.get('about', '')}}}")
    sources = [facts[f"{company}.{document}", name][1] for document, name in pointers]
    return Question(
        id=f"{kind}-{number:02}",
        kind=kind,
        split="tune" if entry.get("tune") else "held_out",
        user=f"{entry['user']}.example",
        question=entry["question"],
        history=tuple(Turn(turn["q"], fill(turn["a"])) for turn in entry.get("history", [])),
        answer=fill(answer) if answer else None,
        sources=tuple(dict.fromkeys(sources)),
        never=tuple(entry.get("never", [])),
    )
