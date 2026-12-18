"""Summarize completed rows only. Check the expected sample count before reporting success."""
import json
import math
import statistics
import sys
from pathlib import Path


def pair(values):
    values = sorted(values)
    return [round(statistics.median(values), 3), round(values[math.ceil(.95 * len(values))-1], 3)]


def summarize(folder):
    samples, profiles = (
        [json.loads(line) for line in (folder / file).read_text().splitlines()]
        for file in ("samples.jsonl", "trace.jsonl")
    )
    report = {}
    for version in (1, 2):
        rows = [r for r in samples if r["version"] == version]
        traces = [r["trace"] for r in profiles if r["version"] == version]
        if not rows or not traces:
            raise ValueError("incomplete comparison")
        result = {"n": len(rows)}
        for key in ("focus", "move", "click", "write", "key", "screen"):
            if key in rows[0]:
                result[key] = {k: pair(r[key][k] for r in rows) for k in rows[0][key]}
        for metric in ("wall", "cpu", "pss", "processes"):
            result[metric] = pair(r[metric] for r in rows)
        result["churn_rows"] = sum(bool(r["churn"]) for r in rows)
        result["cpu_sum"] = round(sum(r["cpu"] for r in rows), 2)
        result["trace_mean"] = {
            name: [round(statistics.mean(t.get(name, [0, 0])[i] for t in traces), 3) for i in (0, 1)]
            for name in sorted(set().union(*traces))
        }
        report[version] = result
    return report


if __name__ == "__main__":
    print(json.dumps(summarize(Path(sys.argv[1])), indent=2))
