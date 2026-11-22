"""Keep local documentation links usable across the API and operator guides."""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def test_relative_documentation_links_resolve():
    pages = list(ROOT.glob("*.md"))
    for folder in ("docs", "examples", "skilling", "verification"):
        pages.extend((ROOT / folder).rglob("*.md"))
    missing = []
    for page in pages:
        prose = re.sub(r"^```.*?^```[^\n]*$", "", page.read_text(encoding="utf-8"), flags=re.M | re.S)
        for target in re.findall(r"\]\(([^()\s]+)\)", prose):
            url = urlsplit(target)
            if url.scheme or url.netloc:
                continue
            dest = page.parent / unquote(url.path) if url.path else page
            if not dest.exists():
                missing.append(f"{page.relative_to(ROOT)} -> {target}")
    assert not missing, "\n".join(missing)
