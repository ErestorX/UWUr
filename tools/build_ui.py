"""Bundle UWUr_db into ui/data.js for the browser pages (ui/index.html, ui/mathhammer.html).

Usage: python tools/build_ui.py      then open ui/index.html in a browser.
(tools/serve_ui.py serves the same bundle directly, no build needed.)

The bundle is a plain JS assignment (window.UWUR_DB = {...}) so the page also works when opened
straight from disk (file://), where fetch() of local JSON is blocked.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from uwur.db import default_root  # noqa: E402
from uwur.eligibility import parse  # noqa: E402
OUT = ROOT / "ui" / "data.js"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def items(folder: Path, sub: str) -> list:
    d = folder / sub
    return [load(f) for f in sorted(d.glob("*.json"))] if d.exists() else []


def with_targets(det: dict) -> dict:
    """Parsed TARGET / eligibility keywords (uwur.eligibility) for the pages' eligibility marks."""
    for s in det.get("stratagems", []):
        s["target_match"] = parse(s.get("target"))
    for e in det.get("enhancements", []):
        e["eligibility_match"] = parse(e.get("eligibility"))
    return det


def bundle(root: Path | None = None) -> dict:
    """The database at `root` (default: uwur.db.default_root, the encrypted bundle in a clone)."""
    db = root or default_root()
    out = {"core_stratagems": with_targets({"stratagems": items(db / "core_rules", "stratagems")})["stratagems"],
           "folders": {}}
    for manifest in sorted(db.rglob("faction.json")):
        folder = manifest.parent
        out["folders"][folder.relative_to(db).as_posix()] = {
            "manifest": load(manifest),
            "faction_rules": items(folder, "faction_rules"),
            "detachments": [with_targets(d) for d in items(folder, "detachments")],
            "datasheets": items(folder, "datasheets"),
        }
    return out


def bundle_text(root: Path | None = None) -> str:
    """The data.js content (also served directly by tools/serve_ui.py)."""
    return "window.UWUR_DB = " + json.dumps(bundle(root), ensure_ascii=False, separators=(",", ":")) + ";\n"


def main() -> None:
    OUT.parent.mkdir(exist_ok=True)
    text = bundle_text()
    OUT.write_text(text, encoding="utf-8")
    data = bundle()
    n = sum(len(f["datasheets"]) for f in data["folders"].values())
    print(f"wrote {OUT.relative_to(ROOT)}: {len(data['folders'])} folders, {n} datasheets, {len(text) // 1024} KB")


if __name__ == "__main__":
    main()
