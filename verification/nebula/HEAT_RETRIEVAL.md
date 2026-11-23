# Fixture experiment for graph heat retrieval

Both rankers put the labeled evidence first on six of seven queries. Both missed the coverage type when asked what protection the Cedar Bridge policy provides. An unrelated deductible question produced zero hits from either ranker. Heat added work without improving recall on this submission. [Per-query rankings and diagnostics](heat_results.json)

| Measure | Lexical overlap | Graph heat |
| --- | ---: | ---: |
| Recall at 3 across seven labeled queries | 0.8571 | 0.8571 |
| Mean reciprocal rank at 3 | 0.8571 | 0.8571 |
| Field facts scored per query | 8 | 8 |
| Additional adjacency entries traversed per query with lexical hits | 0 | 280 |

The runner approves the repository’s synthetic Markdown and endorsement in disposable SQLite storage. Every query first applies the current document-access policy and both time coordinates. The three limit cases select the $2 million original, the $3 million endorsed value and the retained $2 million earlier interval. An excluded reader fails before fact lookup. [Fixture and frozen queries](run_heat.py) · [Authorization and clock tests](test_heat.py)

The baseline orders approved field versions by matched words, then matched field-label words, then stable slot key. Heat uses those scores as its seeds. The graph has eight fact nodes, three entity nodes, eight field-to-owner links and two approved entity relationships. Links carry unit weight in both directions for ranking. Only authorized facts can receive a result position.

The heat kernel uses a continuous-time random walk with diffusion time 1. Each nonempty seed required 14 propagation steps. The omitted-series bound and observed probability-mass error were each below 3.01 × 10⁻¹³. Controls check the exact two-node solution, isolated nodes, disconnected components, reproducibility and configured graph limits. The report records deterministic work counts. It has no hosted latency or cost measurement.

## Reproduce the run

From the repository root, use the project Python environment. The runner uses local fixtures and leaves the application configuration unchanged when it exits.

```bash
python -m verification.nebula.run_heat --output /tmp/fusion-heat-results.json
python -m pytest -q verification/nebula/test_heat.py
```

These author-labeled cases reuse one insurance submission across dates. They cannot establish a ranking advantage on independent submissions. Any production proposal needs a frozen, independently labeled holdout across document families and grant histories, with prespecified relevance, citation, visibility, latency and cost gates. The experiment made no requests to Nebula or any hosted service. [Independent retrieval scoring procedure](RETRIEVAL_SCORING.md)
