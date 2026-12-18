# Follow-up window: 10 November to 17 December 2026

The same scripts as `../data/`, run on 18 December 2026 for the 38 days after the paper's nine-day sprint.
All day boundaries are UTC.

```bash
cd research/fse-2027-industry/data-after
python ../analysis/compute_metrics.py --start 2026-11-10 --end 2026-12-17 --tz +00:00
mkdir -p logs && tail -n +2 failed_runs.csv | cut -d, -f1 | xargs -I{} sh -c 'gh run view {} -R adhit-r/fairmind --log-failed > logs/{}.log'
gh run list -R adhit-r/fairmind --workflow tests.yml --created 2026-11-09..2026-12-18 --limit 3000 \
  --json databaseId,headBranch,createdAt,conclusion > all_runs.json
# Two runs whose only failure is a job cancelled before it started need their job states:
for id in 50144808923 50029746671; do gh run view $id -R adhit-r/fairmind --json jobs > logs/$id.jobs.json; done
python ../analysis/classify_ci_failures.py --runs failed_runs.csv --logs logs --all-runs all_runs.json
python ../analysis/pr_analysis.py --start 2026-11-10 --end 2026-12-17 --rule-at 2026-11-07T19:14:40Z --ci-failures ci_failures.csv
python ../analysis/codeql_at_merge.py prs.csv
python ../analysis/security_alerts.py --start 2026-11-10 --end 2026-12-17 > alerts_summary.json
```

The classifier gained signatures for causes first seen in this window. Rerun on fresh logs for 1 to 9 November,
it reproduces `../data/ci_failures_summary.json` byte for byte.

## Before and after

| | 1-9 Nov (9 days) | 10 Nov-17 Dec (38 days) |
|---|---|---|
| Non-merge commits on main | 386 (42.9 a day) | 300 (7.9 a day) |
| With an AI co-author trailer | 366 (95%) | 262 (87%) |
| Merged pull requests | 174 (19.3 a day) | 221 (5.8 a day) |
| Merged with no approving review | 173 | 215 (6 had one) |
| Merged by the maintainer | 174 | 221 |
| Merged while a required check was running | 19 of 43 after checks became required (44%) | 76 of 221 (34%) |
| Merged with a check that failed or was about to fail | 18 (10%) | 8 (4%) |
| Median minutes from open to merge | 48.2 | 28.1 |
| Merged faster than the backend job takes | 53 | 73 |
| Test-workflow runs that failed | 66 of 231 (29%) | 82 of 541 (15%) |
| Failures caused by the change under test | 12 of 66 (18%) | 47 of 82 (57%) |
| Flaky failures | 27 | 11 (10 concurrency timeout, 1 LLM-judge 401) |
| Breaks on main (failures another change caused) | 25 | 14 |
| CodeQL at merge | not yet required for most | passed 205, not started 15, running 1 |
| OpenSSF Scorecard | 8.5 (10 Nov) | 7.9 (18 Dec); Vulnerabilities 10 to 0 |
| Dependabot alerts opened | 0 | 53 |
| Code-scanning alerts raised | 48 (Scorecard 43, CodeQL 5); 1 still open | 52 (Trivy 42, CodeQL 9, Scorecard 1); 42 still open |

## What this can and cannot support

- **Not a before/after experiment.** The paper's recommended fixes were not adopted: no merge queue, no
  auto-merge (the repository setting is off), and every merge still used the admin bypass of the two-review
  rule. The follow-up window shows the same practice continuing, at a much lower pace.
- **What did change:** merges past a failing check fell from 10% to 4%, and the share of failures that were
  the change's own rose from 18% to 57%: flaky failures fell from 27 to 11 and breaks on main from 25 to 14,
  over four times as many days. A plausible reading is that the maintainer more often waited for checks
  ("merge when green") and that the November flake (evidence revalidation) was fixed. The data shows the change, not its cause.
- **Merges while a check was running stayed common** (34%): waiting for green was not the rule.
- **The windows differ** in length (9 against 38 days) and in pace (19.3 against 5.8 merges a day), so
  compare rates, not counts.
- **The Scorecard fall** is the Vulnerabilities check (open Dependabot and OSV findings on 18 December), not a
  process change.
- Second-rater items in the failure labels: run 48974044356 (labelled flaky, unproven), 45374033704 (labelled
  break on main on a stale merge ref, unconfirmed), and the two runs labelled runner cancellations.
