"""Benchmark report (INTERFACES 5.2).

    python benchmark/report.py benchmark/results/baseline-0.5.0 \
        [--baseline benchmark/results/baseline-0.4.9]

Writes summary.json + report.md next to rows.jsonl. With --baseline every
metric gets a paired per-task delta and a 95% bootstrap CI (>=1000 resamples).
Tasks present on only one side are listed explicitly; metrics with no data are
null, never 0.
"""
import argparse
import json
import os
import random
import statistics


def load_rows(path):
    rows_path = os.path.join(path, "rows.jsonl")
    out = []
    with open(rows_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def summarize(rows):
    n = len(rows)
    ok = sum(1 for r in rows if r["success"])
    silent = sum(1 for r in rows if r.get("silent_failure"))
    durations = sorted(r["duration_s"] for r in rows)
    by_task = {}
    for r in rows:
        t = by_task.setdefault(r["task_id"], {"runs": 0, "ok": 0, "silent": 0,
                                              "durations": []})
        t["runs"] += 1
        t["ok"] += 1 if r["success"] else 0
        t["silent"] += 1 if r.get("silent_failure") else 0
        t["durations"].append(r["duration_s"])
    by_group = {}
    for r in rows:
        g = by_group.setdefault(r["group"], {"runs": 0, "ok": 0, "silent": 0})
        g["runs"] += 1
        g["ok"] += 1 if r["success"] else 0
        g["silent"] += 1 if r.get("silent_failure") else 0
    errors = {}
    for r in rows:
        if r.get("error_class"):
            errors[r["error_class"]] = errors.get(r["error_class"], 0) + 1
    return {
        "runs": n,
        "success": ok,
        "success_rate": round(ok / n, 4) if n else None,
        "silent_failures": silent,
        "p50_s": round(percentile(durations, 50), 4) if durations else None,
        "p95_s": round(percentile(durations, 95), 4) if durations else None,
        "mean_s": round(statistics.fmean(durations), 4) if durations else None,
        "error_classes": errors,
        "by_task": {k: {"runs": v["runs"], "ok": v["ok"], "silent": v["silent"],
                        "p50_s": round(percentile(sorted(v["durations"]), 50), 4)}
                    for k, v in sorted(by_task.items())},
        "by_group": {k: {"runs": v["runs"], "ok": v["ok"],
                         "success_rate": round(v["ok"] / v["runs"], 4),
                         "silent": v["silent"]}
                     for k, v in sorted(by_group.items())},
    }


def percentile(sorted_values, p):
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    k = (len(sorted_values) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = k - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def paired_delta(base_rows, cand_rows):
    """Per-task (candidate - baseline) success and duration deltas."""
    def agg(rows):
        acc = {}
        for r in rows:
            a = acc.setdefault(r["task_id"], {"n": 0, "ok": 0, "durs": []})
            a["n"] += 1
            a["ok"] += 1 if r["success"] else 0
            a["durs"].append(r["duration_s"])
        return acc

    b, c = agg(base_rows), agg(cand_rows)
    both = sorted(set(b) & set(c))
    only_base = sorted(set(b) - set(c))
    only_cand = sorted(set(c) - set(b))
    per_task = []
    for tid in both:
        per_task.append({
            "task_id": tid,
            "success_rate_delta": round(c[tid]["ok"] / c[tid]["n"] - b[tid]["ok"] / b[tid]["n"], 4),
            "p50_delta_s": round(percentile(sorted(c[tid]["durs"]), 50)
                                 - percentile(sorted(b[tid]["durs"]), 50), 4),
            "baseline_runs": b[tid]["n"],
            "candidate_runs": c[tid]["n"],
        })
    deltas = [d["success_rate_delta"] for d in per_task]
    return {
        "paired_tasks": len(both),
        "only_in_baseline": only_base,
        "only_in_candidate": only_cand,
        "success_rate_delta_mean": round(statistics.fmean(deltas), 4) if deltas else None,
        "success_rate_delta_ci95": bootstrap_ci(deltas) if deltas else None,
        "per_task": per_task,
    }


def bootstrap_ci(values, resamples=2000, alpha=0.05, seed=1234):
    if not values:
        return None
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(resamples):
        means.append(statistics.fmean(rng.choice(values) for _ in range(n)))
    means.sort()
    lo = means[int((alpha / 2) * resamples)]
    hi = means[int((1 - alpha / 2) * resamples) - 1]
    return [round(lo, 4), round(hi, 4)]


def render_markdown(name, summary, pair=None):
    lines = ["# Benchmark report: %s" % name, ""]
    lines.append("| metric | value |")
    lines.append("|---|---|")
    for key in ("runs", "success", "success_rate", "silent_failures",
                "p50_s", "p95_s", "mean_s"):
        lines.append("| %s | %s |" % (key, summary.get(key)))
    lines.append("")
    lines.append("## By group")
    lines.append("")
    lines.append("| group | runs | ok | success_rate | silent |")
    lines.append("|---|---|---|---|---|")
    for g, v in summary["by_group"].items():
        lines.append("| %s | %d | %d | %.3f | %d |"
                     % (g, v["runs"], v["ok"], v["success_rate"], v["silent"]))
    lines.append("")
    if summary["error_classes"]:
        lines.append("## Error classes")
        lines.append("")
        for k, v in sorted(summary["error_classes"].items()):
            lines.append("- `%s`: %d" % (k, v))
        lines.append("")
    if pair:
        lines.append("## Paired delta vs baseline")
        lines.append("")
        lines.append("- paired tasks: %d" % pair["paired_tasks"])
        lines.append("- only in baseline: %s" % (pair["only_in_baseline"] or "none"))
        lines.append("- only in candidate: %s" % (pair["only_in_candidate"] or "none"))
        lines.append("- mean success-rate delta: %s (95%% CI %s)"
                     % (pair["success_rate_delta_mean"], pair["success_rate_delta_ci95"]))
        lines.append("")
        lines.append("| task | success delta | p50 delta (s) |")
        lines.append("|---|---|---|")
        for d in pair["per_task"]:
            lines.append("| %s | %+0.3f | %+0.3f |"
                         % (d["task_id"], d["success_rate_delta"], d["p50_delta_s"]))
        lines.append("")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="M4-A benchmark report")
    ap.add_argument("results_dir")
    ap.add_argument("--baseline", default=None)
    args = ap.parse_args(argv)

    rows = load_rows(args.results_dir)
    if not rows:
        print("no rows in %s" % args.results_dir)
        return 1
    summary = summarize(rows)
    out = {"config": os.path.basename(os.path.normpath(args.results_dir)),
           "summary": summary}
    pair = None
    if args.baseline:
        base_rows = load_rows(args.baseline)
        pair = paired_delta(base_rows, rows)
        out["baseline"] = os.path.basename(os.path.normpath(args.baseline))
        out["paired"] = pair
    with open(os.path.join(args.results_dir, "summary.json"), "w",
              encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    md = render_markdown(out["config"], summary, pair)
    with open(os.path.join(args.results_dir, "report.md"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write(md)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
