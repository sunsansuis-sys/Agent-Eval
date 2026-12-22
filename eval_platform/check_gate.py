"""CI exit status for a platform comparison JSON. Never contacts a provider."""
import argparse
import json
from pathlib import Path


def decision(report):
    # Only use the frozen gate, never the interactive what-if result.
    result=report["gate_result"]
    if (result["planned"]!=result["paired"] or result["paired"]<1
            or result["paired"]!=report["paired"] or report["unpaired"]!=0
            or not result["checks"] or any(c["value"] is None for c in result["checks"])):
        return 2
    failed=any(c["value"]>c["limit"] for c in result["checks"])
    expected="regression" if failed else "ok"
    if report["gate"]!=expected or result["status"]!=expected:
        return 2
    return int(failed)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("report",type=Path)
    path=parser.parse_args().report
    try:
        report=json.loads(path.read_text(encoding="utf-8"))
        result=decision(report)
        print(json.dumps(report["gate_result"],ensure_ascii=False))
        return result
    except (KeyError,OSError,ValueError,TypeError) as exc:
        print(f"Invalid comparison report ({type(exc).__name__})")
        return 2


if __name__=="__main__":
    raise SystemExit(main())

