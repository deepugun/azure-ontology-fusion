#!/usr/bin/env python3
"""Render the graph design handout without an image-generation service.

Development-only dependencies: reportlab and the Poppler ``pdftoppm`` command.
Run from the repository: python scripts/render_graph_architecture.py
The SVG and PNG contain page one; the PDF contains both technical pages.
"""

from __future__ import annotations

import argparse
from base64 import b64encode
from html import escape
from pathlib import Path
import shutil
import subprocess

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
import reportlab


WIDTH, HEIGHT = 1190, 842
INK = "#132A45"
MUTED = "#4F6277"
LINE = "#CED9E6"
BLUE = "#1264B0"
TEAL = "#087F80"
PURPLE = "#76509E"
AMBER = "#965D0B"
PAPER = "#FFFFFF"
PALE = "#F3F6FA"
FONT_DIRECTORY = Path(reportlab.__file__).resolve().parent / "fonts"


class Drawing:
    """Small shared vector vocabulary keeps the SVG and PDF in agreement."""

    def __init__(self, canvas: Canvas) -> None:
        self.canvas = canvas
        self.svg: list[str] = []

    def rect(self, x, y, width, height, *, fill=PAPER, stroke=LINE, radius=8, dashed=False):
        c = self.canvas
        c.setFillColor(HexColor(fill))
        c.setStrokeColor(HexColor(stroke))
        c.setLineWidth(1)
        c.setDash([5, 3] if dashed else [])
        c.roundRect(x, HEIGHT - y - height, width, height, radius, fill=1, stroke=1)
        c.setDash([])
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        self.svg.append(
            f'<rect x="{x}" y="{y}" width="{width}" height="{height}" '
            f'rx="{radius}" fill="{fill}" stroke="{stroke}"{dash}/>'
        )

    def text(self, x, y, content, *, size=11, color=INK, bold=False):
        c = self.canvas
        c.setFillColor(HexColor(color))
        c.setFont("Architecture-Bold" if bold else "Architecture", size)
        c.drawString(x, HEIGHT - y, content)
        self.svg.append(
            f'<text x="{x}" y="{y}" font-family="ArchitectureSans,DejaVu Sans,Arial,sans-serif" '
            f'font-size="{size}" font-weight="{700 if bold else 400}" '
            f'fill="{color}">{escape(content)}</text>'
        )

    def line(self, points, *, color=MUTED, width=1.4, dashed=False, arrow=False):
        c = self.canvas
        c.setStrokeColor(HexColor(color))
        c.setLineWidth(width)
        c.setDash([5, 3] if dashed else [])
        path = c.beginPath()
        path.moveTo(points[0][0], HEIGHT - points[0][1])
        for x, y in points[1:]:
            path.lineTo(x, HEIGHT - y)
        c.drawPath(path)
        c.setDash([])
        dash = ' stroke-dasharray="5 3"' if dashed else ""
        coordinates = " ".join(f"{x},{y}" for x, y in points)
        self.svg.append(
            f'<polyline points="{coordinates}" fill="none" stroke="{color}" '
            f'stroke-width="{width}" stroke-linejoin="round"{dash}/>'
        )
        if arrow:
            x, y = points[-1]
            px, py = points[-2]
            if x == px:
                direction = 1 if y > py else -1
                triangle = [(x, y), (x - 4, y - direction * 7), (x + 4, y - direction * 7)]
            else:
                direction = 1 if x > px else -1
                triangle = [(x, y), (x - direction * 7, y - 4), (x - direction * 7, y + 4)]
            path = c.beginPath()
            path.moveTo(triangle[0][0], HEIGHT - triangle[0][1])
            for ax, ay in triangle[1:]:
                path.lineTo(ax, HEIGHT - ay)
            path.close()
            c.setFillColor(HexColor(color))
            c.drawPath(path, fill=1, stroke=0)
            coords = " ".join(f"{ax},{ay}" for ax, ay in triangle)
            self.svg.append(f'<polygon points="{coords}" fill="{color}"/>')

    def card(self, x, y, width, height, title, lines, *, accent=BLUE, fill=PAPER, dashed=False):
        self.rect(x, y, width, height, fill=fill, stroke=accent, dashed=dashed)
        title_width = pdfmetrics.stringWidth(title, "Architecture-Bold", 12.5)
        title_size = min(12.5, 12.5 * (width - 30) / title_width)
        self.text(x + 15, y + 25, title, size=title_size, color=accent, bold=True)
        for index, line in enumerate(lines):
            line_width = pdfmetrics.stringWidth(line, "Architecture", 10.5)
            line_size = min(10.5, 10.5 * (width - 30) / line_width)
            self.text(x + 15, y + 46 + index * 15, line, size=line_size)

    def header(self, title, subtitle, page):
        self.rect(0, 0, WIDTH, HEIGHT, fill=PAPER, stroke=PAPER, radius=0)
        self.rect(0, 0, 14, HEIGHT, fill=INK, stroke=INK, radius=0)
        self.text(44, 38, "AZURE ONTOLOGY FUSION  /  ENGINEERING DESIGN", size=9, color=BLUE, bold=True)
        self.text(44, 72, title, size=27, bold=True)
        self.text(44, 96, subtitle, size=11.5, color=MUTED)
        self.text(1053, 38, f"21 NOV 2026  /  {page}", size=8.2, color=MUTED)

    def svg_document(self):
        styles = []
        for filename, weight in [("Vera.ttf", 400), ("VeraBd.ttf", 700)]:
            encoded = b64encode((FONT_DIRECTORY / filename).read_bytes()).decode("ascii")
            styles.append(
                "@font-face {font-family: ArchitectureSans; "
                f"font-weight: {weight}; src: url(data:font/ttf;base64,{encoded}) format('truetype');}}"
            )
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
            f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
            'aria-label="Azure Ontology Fusion PostgreSQL graph projection architecture">\n'
            '<title>PostgreSQL graph projections: canonical authority and derived generations</title>\n'
            + "<defs><style>" + "\n".join(styles) + "</style></defs>\n"
            + "\n".join(self.svg) + "\n</svg>\n"
        )


def architecture_page(d: Drawing) -> None:
    d.header(
        "POSTGRESQL GRAPH PROJECTIONS",
        "Canonical facts own truth. Scoped, reproducible graph generations serve bounded queries.",
        "01",
    )
    d.line([(44, 119), (76, 119)], color=BLUE, width=2)
    d.text(84, 122, "Module / v1 foundation", size=9, color=MUTED)
    d.line([(259, 119), (291, 119)], color=MUTED, width=1.5, dashed=True)
    d.text(299, 122, "Target application routing / external context", size=9, color=MUTED)
    d.text(850, 122, "Module presence is not live Azure validation.", size=9, color=MUTED)

    d.text(44, 153, "01  SEMANTIC AUTHORITY", size=10, color=TEAL, bold=True)
    d.card(44, 166, 310, 92, "Two ontology discovery paths", [
        "Corpus inference + Fabric ontology agent",
        "Candidate terms + metadata-derived bindings",
        "Discovery outputs require human review",
    ], accent=TEAL, fill="#F0F9F8")
    d.card(402, 166, 310, 92, "Review + compatibility decision", [
        "Resolve IRIs, constraints and source mappings",
        "Approve exact release digest + change scope",
        "No automatic vocabulary publication",
    ], accent=TEAL, fill="#F0F9F8")
    d.card(760, 166, 386, 92, "Approved ontology release", [
        "ontology.ttl + SHACL + extraction profile + bindings",
        "Pins extraction and the graph projector contract",
        "V1 projector accepts one explicitly pinned release",
    ], accent=TEAL, fill="#F0F9F8")
    d.line([(354, 211), (402, 211)], color=TEAL, arrow=True)
    d.line([(712, 211), (760, 211)], color=TEAL, arrow=True)
    d.text(44, 280, "Grounding: full IRIs, field datatypes, qualifiers and approved source-to-ontology mappings.", size=10, color=MUTED)

    d.text(44, 312, "02  EVIDENCE TO CANONICAL FACTS", size=10, color=BLUE, bold=True)
    d.card(44, 326, 280, 83, "Document extraction", [
        "Content Understanding -> Markdown",
        "LLM fields grounded in the ontology",
        "Exact source spans + immutable hashes",
    ], fill="#F2F7FD")
    d.card(44, 428, 280, 67, "Fabric data intake", [
        "Mapped rows + source observation time",
        "Corroboration is evidence, not auto-approval",
    ], fill="#F2F7FD")
    d.card(360, 351, 240, 120, "Review + validation", [
        "Grounding / SHACL checks",
        "Digest-bound candidate approval",
        "Optimistic slot revisions",
        "Payload-bound idempotency",
        "Atomic batch commit",
    ], fill="#F2F7FD")
    d.rect(638, 326, 508, 169, fill="#EFF4FA", stroke=BLUE)
    d.text(655, 351, "POSTGRESQL  /  CANONICAL AUTHORITY", size=13, color=BLUE, bold=True)
    d.text(655, 375, "of_slots + of_versions + of_commands", size=12, bold=True)
    d.text(655, 397, "Scoped identity, two time axes, typed values, evidence and lineage", size=10.5)
    d.text(655, 416, "Every write participates in the same scope advisory-lock protocol", size=10.5)
    d.line([(655, 431), (1129, 431)], color=LINE)
    d.text(655, 452, "of_outbox", size=11.5, bold=True)
    d.text(738, 452, "FactCommitted notifications in the canonical SQL transaction", size=10)
    d.text(655, 476, "A notification requests rebuild; its payload never becomes graph truth.", size=10, color=MUTED)
    d.line([(324, 367), (342, 367), (342, 387), (360, 387)], color=BLUE, arrow=True)
    d.line([(324, 460), (342, 460), (342, 437), (360, 437)], color=BLUE, arrow=True)
    d.line([(600, 410), (638, 410)], color=BLUE, arrow=True)
    d.line([(1065, 258), (1065, 326)], color=TEAL, arrow=True)
    d.text(1076, 303, "release pin", size=8.5, color=TEAL)

    d.text(44, 538, "03  DERIVED GRAPH + CONSUMPTION", size=10, color=PURPLE, bold=True)
    d.card(44, 564, 220, 129, "Service Bus projection worker", [
        "CLI: --projection postgres",
        "Validate event schema + scope",
        "Rebuild authoritative history",
        "ACK only after DB commit",
        "RDF export is a separate target",
    ], accent=BLUE, fill="#F2F7FD")
    d.line([(638, 449), (618, 449), (618, 517), (154, 517), (154, 529)], color=BLUE)
    d.line([(154, 546), (154, 564)], color=BLUE, arrow=True)

    d.rect(300, 554, 530, 166, fill="#F2F7FD", stroke=BLUE)
    d.text(316, 580, "POSTGRESQL  /  V1 PROJECTION FOUNDATION", size=12.5, color=BLUE, bold=True)
    d.text(316, 602, "Generation = canonical fingerprint + ontology digest + projector version", size=10)
    d.rect(316, 615, 146, 72, fill=PAPER, stroke=LINE, radius=5)
    d.text(327, 636, "of_graph_nodes", size=10.5, bold=True)
    d.text(327, 654, "Full IRI + entity/class kind", size=8.7)
    d.text(327, 672, "No mutable fact properties", size=8.7)
    d.rect(472, 615, 190, 72, fill=PAPER, stroke=LINE, radius=5)
    d.text(483, 636, "of_graph_assertions", size=10.5, bold=True)
    d.text(483, 654, "Canonical version FK + provenance", size=8.7)
    d.text(483, 672, "Literal / relationship / membership", size=8.7)
    d.rect(672, 615, 142, 72, fill=PAPER, stroke=LINE, radius=5)
    d.text(683, 636, "of_graph_active", size=10.5, bold=True)
    d.text(683, 654, "Atomic generation pointer", size=8.7)
    d.text(683, 672, "Never a partial rebuild", size=8.7)
    d.text(316, 706, "Strict read: same scope lock + source fingerprint + both temporal filters", size=10, color=BLUE, bold=True)
    d.line([(264, 628), (300, 628)], color=BLUE, arrow=True)
    d.line([(745, 495), (745, 554)], color=BLUE, arrow=True)
    d.text(756, 525, "same database", size=8.5, color=BLUE)

    d.card(860, 554, 286, 109, "Target API / MCP / chatbot route", [
        "Verified principal -> authorized scope",
        "Bounded graph queries + cited assertions",
        "Return generation, time and freshness",
        "Final application routing still to wire",
    ], accent=PURPLE, fill="#F8F4FC", dashed=True)
    d.line([(830, 607), (860, 607)], color=PURPLE, dashed=True, arrow=True)
    d.card(860, 700, 286, 83, "External context stays separate", [
        "Fabric / Work IQ / Web IQ evidence",
        "Delegated access and source permissions",
        "No automatic canonical write-back",
    ], accent=PURPLE, fill="#F8F4FC", dashed=True)
    d.line([(1003, 700), (1003, 663)], color=PURPLE, dashed=True, arrow=True)
    d.text(1015, 687, "retrieval context", size=8.5, color=PURPLE)

    d.rect(44, 746, 786, 37, fill=PALE, stroke=LINE, radius=5)
    d.text(58, 762, "ARTIFACTS  /  Blob + OneLake", size=10, bold=True)
    d.text(278, 762, "Raw files, Markdown, TTL/N-Quads and immutable manifests", size=10)
    d.text(58, 776, "File storage remains separate from the PostgreSQL database; RDF exports are derived interchange artifacts.", size=8.8, color=MUTED)
    d.line([(565, 720), (565, 746)], color=BLUE, arrow=True)

    d.text(44, 806, "Scope = tenant + knowledge base + submission. No graph extension or additional database is required.", size=9.5, bold=True)
    d.text(44, 824, "References: postgresql.org/docs/17/explicit-locking.html  |  w3.org/TR/rdf11-concepts/  |  Implementation details and limits: page 2", size=8.2, color=MUTED)


def mechanics_page(d: Drawing) -> None:
    d.header(
        "TRACEABILITY, TIME AND CONSISTENCY",
        "An edge is a versioned assertion with a proof trail, not an independently editable fact.",
        "02",
    )
    d.text(44, 131, "CANONICAL KEY -> PROJECTED REPRESENTATION", size=10, color=BLUE, bold=True)
    d.rect(44, 145, 524, 212, fill=PAPER)
    d.rect(44, 145, 524, 30, fill="#EFF4FA", stroke=LINE, radius=7)
    d.text(59, 165, "Canonical contract", size=10, bold=True)
    d.text(248, 165, "Projection contract", size=10, bold=True)
    mapping = [
        ("scope_key", "Same tenant / KB / submission boundary"),
        ("slot_key", "Subject + predicate + qualifiers + IRI target"),
        ("version_id", "Stable FK; one assertion per generation"),
        ("valid / recorded intervals", "Native timestamps; [start, end) on both axes"),
        ("ontology_version", "Pinned release + manifest ontology digest"),
        ("evidence + derived_from", "Source spans and predecessor assertion IDs"),
    ]
    for index, (left, right) in enumerate(mapping):
        y = 197 + index * 25
        d.text(59, y, left, size=10.3, bold=True)
        d.text(248, y, right, size=9.5)
        if index < len(mapping) - 1:
            d.line([(59, y + 9), (553, y + 9)], color=LINE, width=0.5)

    d.text(596, 131, "THREE ASSERTION KINDS, THREE DISTINCT MEANINGS", size=10, color=TEAL, bold=True)
    d.card(596, 145, 550, 65, "LITERAL  /  A qualified field value", [
        'coverage -> limit -> "3000000"^^xsd:decimal; currency=USD, basis=occurrence',
        "The value remains on its assertion, preserving evidence and both time axes.",
    ], accent=TEAL, fill="#F0F9F8")
    d.card(596, 219, 550, 65, "RELATIONSHIP  /  A business edge", [
        "policy -> hasCoverage -> coverage; edge carries canonical version identity",
        "Only approved relationship predicates are allowed in business traversal.",
    ], accent=BLUE, fill="#F2F7FD")
    d.card(596, 293, 550, 65, "MEMBERSHIP  /  Ontology classification", [
        "policy -> rdf:type -> Policy; Policy is an ontology class, not another policy",
        "Class membership is excluded from default business traversal hops.",
    ], accent=PURPLE, fill="#F8F4FC")

    d.text(44, 387, "BITEMPORAL CORRECTION  /  THE SAME SYNTHETIC SUBMISSION", size=10, color=BLUE, bold=True)
    d.rect(44, 400, 1102, 184, fill=PALE)
    d.text(59, 423, "Policy GL-2026-001: endorsement learned 15 Nov 2026, effective 1 Jul 2026.", size=11.2, bold=True)
    d.text(59, 462, "Known 1 Nov to 15 Nov", size=10)
    d.text(59, 512, "Known from 15 Nov", size=10)
    d.rect(230, 440, 444, 30, fill="#E2ECF8", stroke=BLUE, radius=4)
    d.text(424, 460, "$2 million", size=11.5, color=BLUE, bold=True)
    d.rect(230, 490, 222, 30, fill="#E2ECF8", stroke=BLUE, radius=4)
    d.text(310, 510, "$2 million", size=11.5, color=BLUE, bold=True)
    d.rect(452, 490, 222, 30, fill="#D7F0EC", stroke=TEAL, radius=4)
    d.text(532, 510, "$3 million", size=11.5, color=TEAL, bold=True)
    d.line([(230, 533), (674, 533)], color=MUTED, width=0.7)
    for x in [230, 452, 674]:
        d.line([(x, 530), (x, 537)], color=MUTED, width=0.7)
    d.text(230, 551, "1 Jan 2026", size=9, color=MUTED)
    d.text(432, 551, "1 Jul 2026", size=9, color=MUTED)
    d.text(624, 551, "1 Jan 2027", size=9, color=MUTED)
    d.text(230, 569, "Business valid time ->   Upper boundaries are exclusive.", size=9, color=MUTED)

    d.line([(711, 435), (711, 570)], color=LINE)
    d.text(735, 446, "Valid at", size=10, bold=True)
    d.text(867, 446, "Known at", size=10, bold=True)
    d.text(1027, 446, "Answer", size=10, bold=True)
    for index, (valid, known, value) in enumerate([
        ("1 Aug 2026", "10 Nov 2026", "$2 million"),
        ("1 Aug 2026", "20 Nov 2026", "$3 million"),
        ("1 Mar 2026", "20 Nov 2026", "$2 million"),
    ]):
        y = 472 + index * 27
        d.text(735, y, valid, size=10)
        d.text(867, y, known, size=10)
        d.text(1027, y, value, size=10, bold=True, color=TEAL if index == 1 else BLUE)
    d.text(735, 562, "Both times are mandatory for reproducible answers.", size=9, color=MUTED)

    d.text(44, 615, "ATOMIC REBUILD  /  ONE SCOPE, ONE DATABASE TRANSACTION", size=10, color=BLUE, bold=True)
    steps = [
        "READ COMMITTED; acquire exclusive scope advisory lock before source reads.",
        "Read bounded canonical history and revisions on that same connection.",
        "Validate intervals, types and lineage; compile a deterministic generation.",
        "Insert generation, nodes and assertions; switch active pointer atomically.",
        "COMMIT, then broker ACK. Failure rolls back; replay cannot rewind truth.",
    ]
    for index, label in enumerate(steps):
        y = 638 + index * 25
        d.rect(44, y - 13, 20, 20, fill=BLUE, stroke=BLUE, radius=4)
        d.text(50, y + 1, str(index + 1), size=10, color=PAPER, bold=True)
        d.text(75, y + 1, label, size=9.8)
    d.text(44, 774, "Strict read: shared scope lock -> fingerprint check -> temporal query -> cited result.", size=10, color=BLUE, bold=True)

    d.rect(774, 605, 372, 180, fill="#FFF8EC", stroke="#DDC28C")
    d.text(789, 627, "BOUNDARIES THAT MUST REMAIN EXPLICIT", size=10, color=AMBER, bold=True)
    cautions = [
        "Old generations may contain stale recorded-time end dates.",
        "Strict freshness applies to historical queries as well.",
        "Identity approvals do not rewrite canonical entity IRIs.",
        "Relationship replacement/retraction needs a canonical command.",
        "V1 projects approved assertions; it performs no OWL inference.",
        "Depth, node/edge budgets and SQL deadlines bound queries.",
        "Markdown evidence hash is distinct from the raw PDF hash.",
        "Roles, API/MCP chat routing and cloud validation remain gates.",
    ]
    for index, line in enumerate(cautions):
        d.text(789, 648 + index * 17, line, size=8.8, color=INK)

    d.text(44, 805, "Provenance: assertion -> canonical version -> Markdown span -> ingestion run -> immutable raw source artifact.", size=9.4, bold=True)
    d.text(44, 823, "References: postgresql.org/docs/17/transaction-iso.html  |  postgresql.org/docs/17/ddl-rowsecurity.html  |  w3.org/TR/rdf11-concepts/", size=8.2, color=MUTED)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "docs" / "graph")
    parser.add_argument("--no-png", action="store_true", help="Render PDF and SVG only; do not require Poppler")
    args = parser.parse_args()
    pdfmetrics.registerFont(TTFont("Architecture", str(FONT_DIRECTORY / "Vera.ttf")))
    pdfmetrics.registerFont(TTFont("Architecture-Bold", str(FONT_DIRECTORY / "VeraBd.ttf")))
    args.output.mkdir(parents=True, exist_ok=True)
    base = args.output / "graph-projection-architecture"
    pdf = base.with_suffix(".pdf")
    canvas = Canvas(str(pdf), pagesize=(WIDTH, HEIGHT), invariant=1, pageCompression=1)
    canvas.setTitle("Azure Ontology Fusion: PostgreSQL graph projection design")
    canvas.setAuthor("Azure Ontology Fusion engineering")
    canvas.setSubject("Canonical provenance, bitemporal graph generations and scoped consistency")
    first = Drawing(canvas)
    architecture_page(first)
    base.with_suffix(".svg").write_text(first.svg_document(), encoding="utf-8")
    canvas.showPage()
    mechanics_page(Drawing(canvas))
    canvas.showPage()
    canvas.save()
    outputs = [pdf, base.with_suffix(".svg")]
    if not args.no_png:
        renderer = shutil.which("pdftoppm")
        if renderer is None:
            raise SystemExit("PDF/SVG generated. Install Poppler or pass --no-png to skip the PNG.")
        subprocess.run(
            [renderer, "-f", "1", "-l", "1", "-r", "144", "-singlefile", "-png", str(pdf), str(base)],
            check=True,
        )
        outputs.append(base.with_suffix(".png"))
    for path in outputs:
        print(path)


if __name__ == "__main__":
    main()
