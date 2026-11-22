"""Apply RDF work budgets during interactive authoring and certificate checks."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar

from rdflib import BNode, Graph

from .rdfs_reasoning import MAX_MATCHES, MAX_TRIPLES


_authoring = ContextVar("ontology_authoring_limits", default=False)


@contextmanager
def authoring_limits():
    token = _authoring.set(True)
    try:
        yield
    finally:
        _authoring.reset(token)


class _BoundedParseGraph(Graph):
    def __init__(self):
        super().__init__()
        self._statements = 0

    def add(self, triple):
        self._statements += 1
        if self._statements > MAX_TRIPLES:
            raise ValueError("Turtle exceeds the authoring statement budget")
        return super().add(triple)


def parser_graph() -> Graph:
    return _BoundedParseGraph() if _authoring.get() else Graph()


def check_authoring_graph(graph: Graph) -> None:
    if _authoring.get():
        check_canonicalization_budget(graph)


def check_canonicalization_budget(graph: Graph) -> None:
    """Bound the permutations among blank nodes with indistinguishable local signatures."""
    if len(graph) > MAX_TRIPLES:
        raise ValueError("Graph exceeds the canonicalization triple budget")
    signatures = defaultdict(list)
    for triple in graph:
        for position, value in enumerate(triple):
            if isinstance(value, BNode):
                signature = tuple("_" if isinstance(term, BNode) else term.n3() for term in triple)
                signatures[value].append((position, signature))
    partitions = Counter(tuple(sorted(rows)) for rows in signatures.values())
    work = len(graph)
    for size in partitions.values():
        for factor in range(2, size + 1):
            work *= factor
            if work > MAX_MATCHES:
                raise ValueError("RDFS blank-node canonicalization exceeds its symmetry budget")
