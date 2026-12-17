"""State of the CodeQL check at merge, for pull requests merged after it became a required check.

Usage: python codeql_at_merge.py [prs.csv] [--codeql-at 2026-11-07T20:29:52Z]
Needs an authenticated `gh`. Reads prs.csv (from pr_analysis.py) and the check runs on each head commit.
The ruleset history gives the time CodeQL was added: gh api repos/adhit-r/fairmind/rulesets/7609395/history
"""
import argparse, collections, csv, json, subprocess
from datetime import datetime

REPO = "adhit-r/fairmind"
T = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[:200])
    return r.stdout


def state(checks, merged):
    """Same rules as merge_state() in pr_analysis.py, for the one check named CodeQL."""
    c = [x for x in checks if x["name"] == "CodeQL" and T(x["started_at"]) and T(x["started_at"]) < merged]
    if not c:
        return "not started"
    if any(T(x["completed_at"]) and T(x["completed_at"]) <= merged and x["conclusion"] == "failure" for x in c):
        return "failed"
    if any(not T(x["completed_at"]) or T(x["completed_at"]) > merged for x in c):
        return "running"
    return "passed"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("prs", nargs="?", default="prs.csv")
    a.add_argument("--codeql-at", default="2026-11-07T20:29:52Z", help="when CodeQL became a required check")
    a = a.parse_args()
    late = [r for r in csv.DictReader(open(a.prs)) if T(r["merged"]) >= T(a.codeql_at)]
    counts = collections.Counter()
    for r in late:
        sha = json.loads(gh("pr", "view", r["pr"], "-R", REPO, "--json", "headRefOid"))["headRefOid"]
        out = gh("api", "--paginate", f"repos/{REPO}/commits/{sha}/check-runs?per_page=100",
                 "-q", ".check_runs[]|{name,conclusion,started_at,completed_at}")
        counts[state([json.loads(l) for l in out.splitlines() if l.strip()], T(r["merged"]))] += 1
    print(json.dumps({"merged_after_codeql_required": len(late), "codeql_state_at_merge": dict(counts)}, indent=2))


if __name__ == "__main__":
    t = datetime(2026, 11, 8, 12, tzinfo=T("2026-11-08T00:00:00Z").tzinfo)  # self-check of state()
    ck = lambda s, e, c: [{"name": "CodeQL", "started_at": s, "completed_at": e, "conclusion": c}]
    assert state([], t) == "not started" and state(ck("2026-11-08T13:00:00Z", None, None), t) == "not started"
    assert state(ck("2026-11-08T11:00:00Z", "2026-11-08T11:30:00Z", "success"), t) == "passed"
    assert state(ck("2026-11-08T11:00:00Z", "2026-11-08T11:30:00Z", "failure"), t) == "failed"
    assert state(ck("2026-11-08T11:50:00Z", "2026-11-08T12:30:00Z", "success"), t) == "running"
    main()
