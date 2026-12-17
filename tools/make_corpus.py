"""Write the test lists (uwur.testing.corpus) for every faction view.

    python tools/make_corpus.py                       # -> corpus/<view>/*.json, corpus/_panel
    python tools/make_corpus.py --out DIR --views orks,necrons
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from uwur.testing import corpus  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=ROOT / "corpus")
    ap.add_argument("--views", default="", help="comma-separated faction views (default: all)")
    args = ap.parse_args(argv)
    total = corpus.make(args.out, [v for v in args.views.split(",") if v] or None)
    print(f"{total['lists']} lists for {total['views']} views in {args.out}")


if __name__ == "__main__":
    main()
