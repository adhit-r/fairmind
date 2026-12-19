# fairmind CLI

The release gate and fairness tests from a terminal or a CI job. One dependency, `httpx`.

```bash
pipx install fairmind-cli
# from a checkout of this repository: pipx install ./apps/cli
export FAIRMIND_API_URL=https://fairmind.example.com/api/proxy  # use the API base shown in Settings → Developers
export FAIRMIND_API_KEY=...        # minted at POST /api/v1/auth/api-keys, valid 365 days
```

## Confirm the destination

Run `fairmind connection --system "$SYSTEM_ID" --expect-org "$ORG_ID" --json` before uploading evidence. This read-only check returns the active organisation, system name and ID, lifecycle stage and timestamp of the latest recorded evidence. A new system returns a null timestamp. A different organisation or system fails the command. It confirms the destination only. Run the release gate separately with `--require-approval` when a person must approve the release. The deployment step stays in your pipeline.

## Commands

```bash
fairmind systems
fairmind gate --system <id>                       # exit 0 go, 2 conditional go, 1 no go
fairmind gate --system <id> --allow-conditional   # exit 0 on conditional go
fairmind gate --system <id> --require-approval    # exit 1 unless the release decision is approved
fairmind test --system <id> --file predictions.csv \
    --outcome repaid --prediction approved --score score --attributes gender,region
fairmind test ... --gate                          # exit by the gate's verdict after the run
```

`test` uploads the CSV, runs disparate impact, demographic parity, equal opportunity, equalized odds and calibration per attribute with bootstrap intervals, and stores the result as measured evidence on the system. `gate` reads the release gate, including four checks plus environmental impact when enabled, confidence, the verdict and the latest release decision.

By default, a go passes even when approval is pending. `--allow-conditional` also accepts a conditional go. With `--require-approval`, only an approved go or approved conditional go passes, even if both flags are set.

A no go always blocks release. A rejection stays in force until a reviewer approves a new request. A retired system returns `no_go` even when its last recorded decision was `approved`.

`test --gate` uses the gate returned with the test. The fairness check must reference the uploaded evidence for the requested system. If group sizes are insufficient or a concurrent run has displaced this evidence, the command exits 3. A completed test outside its thresholds follows the gate verdict and any `--allow-conditional` or `--require-approval` policy.

Exit code 3 means the command itself failed: no network, no key, wrong system id, a column that is not in the file. Add `--json` to any command for the raw response.

## Models on a private network

Behaviour tests (prompt injection, jailbreak, leakage, over-refusal, output bias) normally have the FairMind server call the model, which needs a public https endpoint. When the model only answers inside your network, run the test from a machine that can reach it:

```bash
export FAIRMIND_API_KEY=...         # a FairMind key of a manager in the organisation
export FAIRMIND_TARGET_AUTH=...     # the model's own key, if it needs one; sent only to the model
fairmind eval run EV-SEC-01 --system <id> --local
```

First set the system's connection, on its page, to "A runner inside your network" with the model's URL as this machine sees it (for example `http://10.0.4.12:8000/v1`), the model name or request template, the system prompt and the intended use. FairMind never calls that URL and never stores the model's key.

The run itself stays on FairMind: it writes the probes, judges the answers with your organisation's AI provider and stores the result as evidence like any behaviour test. The CLI picks up each prompt over https, sends it to the model (four at a time, 60 seconds each) and posts the answer back. Nothing connects in to your network. The stored run records that its answers came through your runner. If the CLI stops, the remaining probes fail within a minute and the run is stored as insufficient.

## Getting a system ready for a framework audit

One command reads where a system stands against a framework and does what can be done from here:

```bash
fairmind audit ISO42001 --system <id>                                  # read only: open clauses and the evaluations that test them
fairmind audit ISO42001 --system <id> --run --inputs plan.json --share # run them, build the pack, mint the auditor link
```

It reads the clause map for that framework, then finds the catalogue evaluations that test each open clause and shows, per evaluation, this system's latest result and what it needs to run (files and params, or nothing for a behaviour test). With `--run` it runs every mapped evaluation that has not passed for this system. An evaluation that needs files or params runs only when `--inputs` supplies them; otherwise it is skipped and the exact `fairmind eval run ...` line is printed. One failure does not stop the rest. `--local` runs behaviour tests through this machine, as in the section above. `--pack` builds the inspection pack after the runs, so it freezes their evidence; `--share` also mints the auditor link. It ends by reading the clause map again and listing each clause still open with the gate check it waits on. Exit 0 when no clause of the framework is open, 1 when any is.

`plan.json` gives each evaluation its files (paths relative to the plan file) and params; `connection: true` reads the organisation's agent platform instead of files. `fairmind eval show <id>` lists what an evaluation takes.

```json
{
  "EV-DAT-04": {"files": {"dataset": "data/train.csv"}, "params": {"rules": {"region": "required"}}},
  "EV-TST-01": {"files": {"predictions": "data/preds.csv"}, "params": {"baseline": 0.81}}
}
```

A clause's state comes from the release gate's five checks (fairness, data governance, human oversight, monitoring, environmental). A passing evaluation is stored and hashed into the pack as evidence, but it does not close its clause on its own: the clause closes when its gate check has evidence. For ISO 42001 every mapped evaluation reads files (datasets, predictions, logs, lineage records), so `--run` does nothing for it without `--inputs`.

## In GitHub Actions

```yaml
- uses: adhit-r/fairmind/.github/actions/fairmind-gate@main   # in this repository: ./.github/actions/fairmind-gate
  with:
    system: ${{ vars.FAIRMIND_SYSTEM_ID }}
    api-url: ${{ vars.FAIRMIND_API_URL }}
    api-key: ${{ secrets.FAIRMIND_API_KEY }}
    predictions: artifacts/predictions.csv       # optional: run the test first
    outcome: repaid
    prediction: approved
    attributes: gender,region
    require-approval: "true"                      # optional: fail unless the release decision is approved
```

With `predictions`, a missing file, rejected submission or missing evidence fails the job. Without `predictions`, the Action reads the current system gate once. Both paths use the same response for the job log, decision and `verdict` and `approval` outputs. Make your deployment depend on the gate job succeeding. The `approval` output alone can reflect a decision made before retirement. If you override `cli-source`, that CLI must support `--github-output` and the gate options above.
