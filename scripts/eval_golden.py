"""Run the golden dataset eval (deterministic audit + optional live + LLM judge).

Offline default (no DB, no keys needed):
    python scripts/eval_golden.py

Live PostGIS run (single-table answered entries only):
    python scripts/eval_golden.py --execute

With LLM-as-judge on answered runs (needs GROQ/GEMINI keys):
    python scripts/eval_golden.py --execute --judge

Options:
    --golden PATH        golden JSON (default data/golden_datasets/sample_golden_dataset.json)
    --limit N            first N entries only
    --category C         repeatable category filter (e.g. --category simple_lookup)
    --execute            run single-table answered entries via pg_pipeline (skips
                         multi-table joins + clarify/error/file_download negatives)
    --judge              call the LLM judge for answered runs (falls back to
                         deterministic scores when keys fail)
    --out PATH           write full JSON report (default data/golden_datasets/last_eval_report.json)
    --fail-under RATE    exit 1 when pass_rate < RATE (default 0.0 = never fail)

Exit code is 1 only via --fail-under; query-level failures never raise.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from geoagent.services.pg_eval import GOLDEN_DEFAULT, load_golden, run_golden


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Golden-dataset eval for the PostGIS NL->SQL pipeline.")
    parser.add_argument("--golden", default=str(GOLDEN_DEFAULT))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--category", action="append", default=None)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--out", default=str(Path(GOLDEN_DEFAULT).parent / "last_eval_report.json"))
    parser.add_argument("--fail-under", type=float, default=0.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        golden = load_golden(args.golden)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    report = run_golden(
        golden["queries"], schema=golden["schema"],
        execute=args.execute, use_llm=args.judge,
        limit=args.limit, categories=args.category,
    )
    report["golden"] = {"path": golden["path"], "version": golden["version"]}
    report["mode"] = {"execute": args.execute, "judge": args.judge}

    print(f"golden v{golden['version']}: {report['passed']}/{report['total']} passed "
          f"(rate {report['pass_rate']}) [execute={args.execute} judge={args.judge}]")
    for category in sorted(report["by_category"]):
        bucket = report["by_category"][category]
        print(f"  {category:24s} {bucket['passed']:3d}/{bucket['total']:3d}")
    failures = [r for r in report["results"] if not r["passed"]][:15]
    for failure in failures:
        detail = "; ".join(failure["issues"][:2]) or "no detail"
        print(f"  FAIL {failure['id']} ({failure['category']}): {detail}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"report -> {out_path}")

    if report["pass_rate"] < args.fail_under:
        print(f"ERROR: pass_rate {report['pass_rate']} < --fail-under {args.fail_under}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
