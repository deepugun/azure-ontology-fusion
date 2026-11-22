"""One synthetic submission, deterministic local replay. No claim of live LLM inference."""
from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass
class ParsedDocument:
    markdown: str
    raw_response: dict


class LocalMarkdownParser:
    def analyze_bytes(self, analyzer_id: str, content: bytes, content_type: str):
        if content_type not in ("text/markdown", "text/plain"):
            raise ValueError("local replay accepts Markdown/text; PDF requires Content Understanding")
        markdown = content.decode("utf-8")
        return ParsedDocument(markdown, {"status": "Succeeded", "mode": "local_replay", "analyzerId": analyzer_id,
                                         "result": {"contents": [{"markdown": markdown}]}})


class FixtureModel:
    """Replays approved expected values ONLY when literal evidence exists in this chunk."""
    def __init__(self, expected_fields: dict):
        self.expected_fields = expected_fields

    def complete_json(self, messages: list[dict], schema: dict, name: str):
        if name not in {"ontology_fields", "ontology_missing_fields"}:
            raise ValueError("fixture model only supports the single submission extraction replay")
        markdown = json.loads(messages[-1]["content"])["markdown"]
        out = {}
        for key in schema["properties"]:
            item = self.expected_fields.get(key)
            if item and item["quote"] in markdown:
                start = markdown.index(item["quote"])
                out[key] = {"value": item["value"], "quote": item["quote"], "start": start, "end": start + len(item["quote"])}
            else:
                out[key] = dict(value=None, quote=None, start=None, end=None)
        return out
