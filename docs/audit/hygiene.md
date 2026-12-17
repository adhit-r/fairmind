# Repository hygiene

## Removed

`apps/frontend/build_log.txt` was captured Next.js build output. The first grep identified the build command at line 3. The second found no tracked consumers (exit 1).

```sh
git grep -n 'next build' -- apps/frontend/build_log.txt
git grep -n -I -F 'build_log.txt' -- ':!apps/frontend/build_log.txt' ':!.gitignore' ':!docs/audit/hygiene.md'
```

Before removal, the following inventory returned only that log. Neither `cors-test.png` nor `debug-spacing.png` was tracked. The three report and screenshot directories had no tracked files anywhere in the repository.

```sh
git ls-files | grep -E '(^|/)(playwright-report|test-results|features_screenshots)/|^apps/frontend/[^/]+\.(png|jpg|jpeg|webp|gif|log|txt|har)$'
```

The root `.gitignore` now covers frontend build logs and `features_screenshots/`. Existing rules cover PNG files, `playwright-report/` and `test-results/`.

## Retained backend paths

| Path under `apps/backend` | Evidence |
| --- | --- |
| `requirements.txt` | CI uses uv, but `Dockerfile:22-23` copies this file and runs `pip install --require-hashes -r requirements.txt`. |
| `core/` | `api/main.py:31-35` imports the middleware at startup. |
| `domain` | A symlink to `src/domain`. `api/main.py:228,291` imports `domain.compliance`. Scripts add the backend root to the module search path, including `scripts/setup_db.py:22`. |
| `app/`, `archive/` | Neither exists in the backend root on this branch. |

```sh
git grep -n -I -E 'requirements\.txt|uv sync' -- apps/backend/Dockerfile .github/workflows apps/backend/scripts
git ls-tree HEAD:apps/backend | grep -E '[[:space:]](core|domain|app|archive)$'
readlink apps/backend/domain
git grep -n -E '^[[:space:]]*(import|from)[[:space:]]+(core|domain|app|archive)([[:space:].]|$)' -- '*.py'
git grep -n -E 'sys\.path|PYTHONPATH' -- apps/backend .github/workflows
```

Both scripts from `.github/workflows/reorg-guardrails.yml` passed. `bash tooling/check_no_archive_imports.sh` checks for imports outside archives. `bash tooling/check_backend_layer_boundaries.sh` checks the API, application and domain layers under `apps/backend/src`.
