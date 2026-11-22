"""Explainable candidate matching; never automatically links or merges business identities."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class EntityRecord:
    source_id: str
    entity_type: str
    display_name: str
    stable_identifiers: tuple[str, ...] = ()


@dataclass(frozen=True)
class MatchProposal:
    left_source_id: str
    right_source_id: str
    reason: str
    score: float
    requires_review: bool = True


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[^\W_]+", normalized, flags=re.UNICODE))


def propose_entity_matches(left: EntityRecord, candidates: list[EntityRecord],
                           *, max_candidates: int = 1000) -> list[MatchProposal]:
    """Generate deterministic, high-precision proposals, not fuzzy automatic merges.

    A stable identifier must be namespaced (e.g. 'policy:ABC-123'), otherwise
    identifiers from unrelated systems could collide. Identical names are
    deliberately low-confidence: a steward must resolve legal identity.
    """
    if not 1 <= max_candidates <= 10000 or len(candidates) > max_candidates:
        raise ValueError("entity candidate budget exceeded")
    if not left.source_id or not left.entity_type or not left.display_name.strip():
        raise ValueError("entity record requires source, type, and name")
    if any(":" not in x or not x.split(":", 1)[1].strip() for x in left.stable_identifiers):
        raise ValueError("identifiers must be namespaced")
    left_ids = set(left.stable_identifiers)
    proposals = []
    for candidate in candidates:
        if not candidate.source_id or not candidate.entity_type or not candidate.display_name.strip():
            raise ValueError("candidate requires source, type, and name")
        if any(":" not in x or not x.split(":", 1)[1].strip() for x in candidate.stable_identifiers):
            raise ValueError("identifiers must be namespaced")
        if candidate.source_id == left.source_id or candidate.entity_type != left.entity_type:
            continue
        shared = left_ids.intersection(candidate.stable_identifiers)
        if shared:
            reason, score = "matching namespaced stable identifier", 1.0
        elif _normalize(left.display_name) == _normalize(candidate.display_name):
            reason, score = "normalized name only; legal identity unverified", 0.65
        else:
            continue
        proposals.append(MatchProposal(left.source_id, candidate.source_id, reason, score))
    return sorted(proposals, key=lambda x: (-x.score, x.right_source_id))
