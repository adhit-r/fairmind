"""Classify the failed test-workflow runs by root cause from their failed-job logs.

Usage: python classify_ci_failures.py --runs failed_runs.csv --logs LOGDIR --all-runs all_runs.json --out DIR
failed_runs.csv comes from compute_metrics.py; LOGDIR holds `gh run view <id> --log-failed` output as <id>.log;
all_runs.json is `gh run list --workflow tests.yml --json databaseId,headBranch,createdAt,conclusion`.
For a run whose log is empty, LOGDIR may also hold <id>.jobs.json (`gh run view <id> --json jobs`).
Signatures were written after reading the logs; each maps a log pattern to a cause and whether the failure
was caused by the change under test.
"""
import argparse, csv, json, os, re, statistics, collections

# (cause, caused_by_change_under_test, pattern). First matching non-flaky signature wins; flaky ones last.
SIGS = [
    ("dependency upgrade broke an API", True, r"_IncludedRouter' object has no attribute 'path'"),
    ("dependency or environment", True, r"No module named 'psycopg'"),
    ("type error", True, r"error TS\d+"),
    ("design-rule ratchet", True, r"Frontend design rule counts changed"),
    ("break on main: SQLite-only SQL", False, r"no such function: right"),
    ("break on main: changed golden values", False, r"P01: confidence_score expected"),
    ("regression in the change", True, r"FAILED tests/(test_evaluation_worker_job_lifecycle|test_gate_explain|test_fairness_runs"
                                       r"|test_registration_approval|test_applicability|test_tasks|domain/compliance/test_compliance_automation_manual)"),
    ("regression in the change", True, r"validation error for ProductionSettings"),
    ("frontend unit test", True, r"^frontend\t.*name: 'AssertionError'"),
    ("break on main: architecture boundary rule", False, r"eval_engines/suites\.py:193:\s+from src\.api\."),
    ("architecture boundary rule", True, r"Boundary violation: "),
    ("break on main: unknown role 'member'", False, r"Unknown role 'member'"),
    ("break on main: lint error", False, r"error\s+`'` can be escaped with"),
    ("lint error", True, r"Found \d+ errors?\.$"),
    ("async-handler rule", True, r"FAILED tests/test_no_blocking_handlers\.py"),
    ("browser test", True, r"Error: strict mode violation"),
    ("new advisory against a dependency (npm audit)", False, r"\d+ (high|critical) severity vulnerabilit"),
    ("runner: apt mirror unreachable", False, r"E: Failed to fetch .*Temporary failure resolving"),
    ("runner: job cancelled before it started", False, r"^job \S+ cancelled, 0 steps$"),
    ("flaky: sandbox OOM classification", False, r"FAILED tests/test_sandbox_docker.py::test_memory_limit"),
    ("flaky: concurrency timeout", False, r"FAILED tests/test_owner_decision_override_postgres.py"),
    ("flaky: evidence revalidation", False, r"FAILED tests/test_verified_evidence_admission_postgres.py"),
    ("flaky: LLM judge routes rejected the test token", False, r"FAILED tests/test_llm_judge_routes\.py.*401"),
]

# Branch whose pull request introduced each break on main.
ORIGIN = {"break on main: changed golden values": "task/fairmind-e-ccai-review",
          "break on main: architecture boundary rule": "task/fix-broken-wiring",
          "break on main: unknown role 'member'": "task/rbac-org-roles",
          "break on main: lint error": "fix/eval-depth"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs"); p.add_argument("--logs"); p.add_argument("--all-runs"); p.add_argument("--out", default=".")
    a = p.parse_args()
    failed = list(csv.DictReader(open(a.runs)))
    allruns = sorted(json.load(open(a.all_runs)), key=lambda r: r["createdAt"])
    rows = []
    for r in failed:
        # Only failure lines: full logs also list passing tests by name. The boundary check, apt and npm audit
        # report without the word error, so their failure lines are kept too.
        log = "\n".join(l for l in open(f"{a.logs}/{r['databaseId']}.log").read().splitlines()
                         if re.search(r"FAILED |Error|error|expected|counts changed"
                                      r"|Boundary violation|:\d+:\s+from |E: Failed to fetch|severity vulnerabilit", l))
        # A job cancelled before it got a runner leaves no log; <id>.jobs.json (`gh run view <id> --json jobs`) shows it.
        jobs = f"{a.logs}/{r['databaseId']}.jobs.json"
        if os.path.exists(jobs):
            log += "".join(f"\njob {j['name']} {j['conclusion']}, {len(j['steps'])} steps" for j in json.load(open(jobs))["jobs"])
        hits = [(c, own) for c, own, pat in SIGS if re.search(pat, log, re.M)]
        cause, own = hits[0] if hits else ("run-level failure, no failed job log", False)
        # A break on main is the change's own failure on the branch that introduced it.
        if ORIGIN.get(cause) == r["headBranch"]:
            cause, own = "regression in the change", True
        later = [x for x in allruns if x["headBranch"] == r["headBranch"] and x["createdAt"] > r["createdAt"]]
        n = next((i + 1 for i, x in enumerate(later) if x["conclusion"] == "success"), None)
        rows.append({"run": r["databaseId"], "created": r["createdAt"], "branch": r["headBranch"], "event": r["event"],
                     "failed_jobs": r["failed_jobs"], "cause": cause, "caused_by_change": own,
                     "also": ";".join(c for c, _ in hits[1:]), "runs_to_green": n if n else "", "url": r["url"]})
    with open(f"{a.out}/ci_failures.csv", "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys()); w.writeheader(); w.writerows(rows)
    by = collections.defaultdict(list)
    for x in rows:
        by[x["cause"]].append(x)
    summary = [{"cause": c, "runs": len(v), "caused_by_change": v[0]["caused_by_change"],
                "median_runs_to_green": statistics.median([x["runs_to_green"] for x in v if x["runs_to_green"]] or [0])}
               for c, v in sorted(by.items(), key=lambda kv: -len(kv[1]))]
    json.dump(summary, open(f"{a.out}/ci_failures_summary.json", "w"), indent=1)
    for s in summary:
        print(f"{s['runs']:3d}  own={str(s['caused_by_change']):5s}  median_to_green={s['median_runs_to_green']}  {s['cause']}")
    print("caused by change under test:", sum(x["caused_by_change"] for x in rows), "of", len(rows))


if __name__ == "__main__":
    main()
