"""Governed corpus-wide ontology induction, inspired by discovery/evolution patterns.

Only proposals are produced; this module never modifies an approved release.
No FalkorDB dependency or network call is required. The caller supplies a
structured-output Foundry-compatible model and a bounded, authorized corpus.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Protocol

from rdflib import Graph, OWL, RDF, RDFS, URIRef

from .contracts import ConceptProposal, SourceEvidence, digest
from .extraction import discover_corpus
from .ontology import canonical_ttl, parse_ttl, proposals_to_ttl


class DiscoveryModel(Protocol):
    def complete_json(self, messages: list[dict], schema: dict, name: str) -> dict: ...


@dataclass(frozen=True)
class CorpusSource:
    source_id: str
    markdown: str


@dataclass(frozen=True)
class DiscoveryConfig:
    namespace: str
    max_documents: int = 100
    max_total_characters: int = 1_000_000
    max_document_characters: int = 100_000
    max_candidates_per_document: int = 500
    min_distinct_sources: int = 1


@dataclass(frozen=True)
class DiscoveryReport:
    proposals: tuple[ConceptProposal, ...]
    extensions: tuple[ConceptProposal, ...]
    existing_matches: tuple[str, ...]
    conflicts: tuple[dict, ...]
    unsupported: tuple[dict, ...]
    coverage: dict
    proposed_ttl: str
    approved_ttl_sha256: str | None = None

    def to_dict(self) -> dict:
        return {
            "proposals": [p.model_dump() for p in self.proposals],
            "extensions": [p.model_dump() for p in self.extensions],
            "existing_matches": list(self.existing_matches),
            "conflicts": list(self.conflicts),
            "unsupported": list(self.unsupported),
            "coverage": self.coverage,
            "proposed_ttl": self.proposed_ttl,
            "approved_ttl_sha256": self.approved_ttl_sha256,
            "review_required": True,
            "approved_ontology_mutated": False,
        }


def _signature(proposal: ConceptProposal) -> tuple:
    return (proposal.kind, proposal.label, proposal.definition, proposal.domain, proposal.range)


def _approved_signature(graph: Graph, proposal: ConceptProposal) -> tuple | None:
    uri = URIRef(proposal.iri)
    kinds = [str(t).rsplit('#', 1)[-1] for t in graph.objects(uri, RDF.type) if t in (OWL.Class, OWL.DatatypeProperty, OWL.ObjectProperty)]
    if not kinds:
        return None
    labels = sorted(map(str, graph.objects(uri, RDFS.label)))
    definitions = sorted(map(str, graph.objects(uri, RDFS.comment)))
    domains = sorted(map(str, graph.objects(uri, RDFS.domain)))
    ranges = sorted(map(str, graph.objects(uri, RDFS.range)))
    return (sorted(kinds), labels, definitions, domains, ranges)


def discover_ontology_from_corpus(
    model: DiscoveryModel,
    sources: list[CorpusSource],
    config: DiscoveryConfig,
    *,
    approved_ttl: str = "",
) -> DiscoveryReport:
    """Aggregate grounded proposals across a corpus and propose additions only.

    Same IRI + incompatible definitions is a conflict, not a silent overwrite.
    Matching local labels with different IRIs are NOT merged automatically.
    Each candidate retains source-level provenance and requires human approval.
    """
    if not config.namespace.startswith(('https://', 'urn:')):
        raise ValueError('ontology namespace must be absolute')
    if (config.max_documents < 1 or config.max_total_characters < 1 or
        config.max_document_characters < 1 or config.max_candidates_per_document < 1):
        raise ValueError('discovery budgets must be positive')
    if not sources or len(sources) > config.max_documents:
        raise ValueError('corpus document count outside configured budget')
    if len({s.source_id for s in sources}) != len(sources):
        raise ValueError('duplicate source IDs')
    if any(not s.source_id.strip() or not s.markdown.strip() for s in sources):
        raise ValueError('each source needs a stable ID and nonempty Markdown')
    if any(len(s.markdown) > config.max_document_characters for s in sources):
        raise ValueError('document exceeds configured character budget')
    if sum(len(s.markdown) for s in sources) > config.max_total_characters:
        raise ValueError('corpus exceeds configured character budget')
    if config.min_distinct_sources < 1:
        raise ValueError('minimum source support must be positive')
    approved = parse_ttl(approved_ttl) if approved_ttl else Graph()
    grouped: dict[str, list[ConceptProposal]] = defaultdict(list)
    for source in sorted(sources, key=lambda s: s.source_id):
        discovered = discover_corpus(model, source.markdown, source.source_id, config.namespace)
        if len(discovered) > config.max_candidates_per_document:
            raise ValueError('document exceeds candidate budget')
        for proposal in discovered:
            grouped[proposal.iri].append(proposal)
    proposals: list[ConceptProposal] = []
    extensions: list[ConceptProposal] = []
    matches: list[str] = []
    conflicts: list[dict] = []
    unsupported: list[dict] = []
    for iri, candidates in sorted(grouped.items()):
        signatures = {_signature(p) for p in candidates}
        if len(signatures) != 1:
            conflicts.append({'iri': iri, 'reason': 'INCONSISTENT_CORPUS_DEFINITIONS', 'sources': sorted({e.source_id for p in candidates for e in p.evidence})})
            continue
        evidence_by_key: dict[tuple, SourceEvidence] = {}
        for candidate in candidates:
            for e in candidate.evidence:
                evidence_by_key[(e.source_id, e.locator, e.sha256)] = e
        support = len({e.source_id for e in evidence_by_key.values()})
        if support < config.min_distinct_sources:
            unsupported.append({'iri': iri, 'reason': 'INSUFFICIENT_SOURCE_SUPPORT', 'support': support})
            continue
        merged = candidates[0].model_copy(update={'evidence': [evidence_by_key[k] for k in sorted(evidence_by_key)]})
        proposals.append(merged)
        approved_sig = _approved_signature(approved, merged)
        if approved_sig is None:
            # Existing vocabulary is not overwritten, even when its IRI is not a class/property.
            if any(approved.triples((URIRef(iri), None, None))):
                conflicts.append({'iri': iri, 'reason': 'EXISTING_IRI_NOT_SUPPORTED_CLASS_OR_PROPERTY'})
            else:
                extensions.append(merged)
        else:
            kinds, labels, definitions, domains, ranges = approved_sig
            if (kinds != [merged.kind] or
                (labels and merged.label not in labels) or
                (definitions and merged.definition not in definitions) or
                (merged.domain and domains != [merged.domain]) or
                (merged.range and ranges != [merged.range])):
                conflicts.append({'iri': iri, 'reason': 'APPROVED_ONTOLOGY_CONFLICT', 'approved': approved_sig, 'proposed': _signature(merged)})
            else:
                matches.append(iri)
    # A conflicting or unsupported candidate must never enter a release draft.
    rejected_iris = {x['iri'] for x in conflicts}
    extensions = [p for p in extensions if p.iri not in rejected_iris]
    return DiscoveryReport(
        proposals=tuple(proposals), extensions=tuple(extensions), existing_matches=tuple(matches),
        conflicts=tuple(conflicts), unsupported=tuple(unsupported),
        coverage={'documents': len(sources), 'total_candidates': sum(map(len, grouped.values())),
                  'unique_iris': len(grouped), 'supported': len(proposals),
                  'extensions': len(extensions), 'existing_matches': len(matches),
                  'conflicts': len(conflicts), 'unsupported': len(unsupported),
                  'source_hashes': {s.source_id: digest(s.markdown.encode()) for s in sources}},
        proposed_ttl=proposals_to_ttl(extensions) if extensions else '',
        approved_ttl_sha256=digest(canonical_ttl(approved).encode()) if approved_ttl else None,
    )
