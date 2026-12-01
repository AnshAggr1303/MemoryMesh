"""Loads seed/registry.yaml: predicates, contexts and the trust table."""

from dataclasses import dataclass
from pathlib import Path

import yaml

from app.models import Predicate

# backend/app/registry.py -> repo root / seed / registry.yaml
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "seed" / "registry.yaml"


@dataclass(frozen=True)
class Registry:
    predicates: dict[str, Predicate]
    contexts: list[str]
    trust: dict[str, float]

    def trust_for(self, source_type: str) -> float:
        # An unknown source type is a config error, so fail loudly instead of guessing a trust.
        return self.trust[source_type]


def load_registry(path: Path = DEFAULT_PATH) -> Registry:
    data = yaml.safe_load(path.read_text())
    preds = [Predicate(**p) for p in data["predicates"]]
    return Registry(
        predicates={p.name: p for p in preds},
        contexts=list(data["contexts"]),
        trust={k: float(v) for k, v in data["trust"].items()},
    )
