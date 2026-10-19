# stonks — suggestions

Written 2026-10-19, against `06518b9` (working tree: 21 files with file-mode
flips only, 0 content lines changed).
Method: headless Chromium on the built `site/index.html` (light and dark, 390,
1440 and 1920 px). A read of `.gitignore`, the tracked file list and
`.github/workflows/refresh.yml`. The repo's Actions run history and workflow
state were checked through `gh`.

**Nothing below is implemented. No code was changed**, and no workflow was
triggered: deploying the public site is your call.

## Result

The public-repo privacy rule holds. The repo is PUBLIC, `.gitignore`
excludes every CSV but `holdings.example.csv`, plus `cache/`, `site/` and
`reports/`. The only tracked non-code files are `.gitignore` and the example
CSV, and the example's diff is a mode flip, not data. The site renders with 0
errors, and its stale-data banner (`staleCheck()`) is in place.

## Part A — findings, ranked

### A1 · BUG (high, deployed): the daily refresh stopped on 11 September

The workflow runs weekdays at 13:00 UTC. `gh run list` shows 23 runs, every
one `success`, and the newest is **2026-09-11T16:55Z**. Nothing has run in the
five weeks since (about 26 missed weekdays), yet `gh workflow list` still
reports the workflow **active**. So the public scanner has been serving 11
September prices since then. The banner says so, which is the
degrade-visibly rule working, but nothing told you.

The cause is not established. GitHub's "no activity in 60 days" auto-disable
would date from the last push (14 Aug) and only fire around 13 Oct, and it
would show the workflow as disabled.
**Suggested fix, in order:**
1. Actions → Refresh scan and deploy → **Run workflow** (`workflow_dispatch`
   is wired). This also counts as activity.
2. If the next weekday's 13:00 UTC run still doesn't appear, disable and
   re-enable the workflow.
3. Don't rely on the schedule alone: a push of any commit within 60 days keeps
   the timer alive. The 14 Aug push was the last one.

### A2 · NOISE (low): 21 files show as modified with no content change

The synced folder flips modes to `100755`, the same thing Docket's audit
(N1) hit. `git config core.fileMode false` in this repo clears the noise
without touching any file.

## Out of scope

- The screening model (gates, weights). It wasn't changed, and its
  calibration is a finance judgement, not a code defect.
- The local CLI. It wasn't run, because a run writes `cache/` and `reports/`.
