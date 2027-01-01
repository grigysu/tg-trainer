"""Shows what people reported as wrong.

    python scripts/show_reports.py        a list of all reports
    python scripts/show_reports.py 3      everything about report 3: question, answer, search words, excerpts, log

Each report is also a file in data/reports.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import DATA_DIR  # noqa: E402
from tools.reports import Reports  # noqa: E402

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("number", nargs="?", type=int)
    number = parser.parse_args().number
    reports = Reports(DATA_DIR / "reports").read()
    if not reports:
        print("No reports yet.")
    for report in reports:
        if number is None:
            shown = report["shown"]
            print(f"{report['number']:>3}  {report['time'][:16]}  {shown.get('kind', 'general'):8}{report['comment'] or '(no comment)'}")
            if shown:
                print(f"     asked: {shown['question']}\n     shown: {' '.join(shown['answer'].split())[:200]}")
        elif report["number"] == number:
            print(json.dumps(report, ensure_ascii=False, indent=2))
