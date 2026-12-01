# MergeSeason: runbook

What to do when a run fails. Nothing here loses data: every command can be run again and carries on from where it stopped.

## The daily run, in order

```bash
python -m mergeseason collect --all     # new PRs, PRs that reached day 30, state changes
python -m mergeseason export            # writes site/data/ only if the totals look sane
```

The published files change only when `export` succeeds. If any step fails, yesterday's files stay live.

## The scheduled job

`.github/workflows/daily.yml` does the same on GitHub each day at 01:30 UTC: fetch the newest backup from the private repository, collect, back up, export, publish. It runs only while the repository variable `DAILY_ENABLED` is `true`. To pause it, set the variable to anything else.

It needs two secrets: `COLLECT_TOKEN` (read-only, public repositories) and `DATA_REPO_TOKEN` (contents read and write, on the private backup repository only).

## Where to look first

| What | Where |
|---|---|
| What the run printed | `data/collect_log*.txt`, or the job log |
| Lines that matter | `stopped:` (a repository failed), `CHECKPOINT` (hourly progress), `waiting` (GitHub's allowance) |
| How each run ended | `SELECT id, started, finished, status, calls, api_points FROM runs ORDER BY id DESC LIMIT 5;` in `data/mergeseason.db` |
| Repositories not finished | `SELECT full_name FROM repos WHERE p2_done = 0 OR complete = 0;` |

## Cases

### 1. The token expired or was revoked
**Shows as:** every repository `stopped:` with `HTTP 401` or "Bad credentials".
**Do:** create a new read-only token (public repositories only, no write access), replace the `GITHUB_TOKEN` secret, run again. Put the new expiry date in the calendar.

### 2. GitHub's allowance ran out
**Shows as:** `waiting N min` lines, or `HTTP 403 secondary rate limit`.
**Do:** nothing. The collector waits and continues. If the job's time limit ends first, the next run carries on. Do not start more than two collectors on one token.

### 3. The job ran out of time
**Shows as:** the log ends without a final summary line; the last `runs` row says `running`.
**Do:** run it again. To split the work on purpose, use `--hours N`, which stops cleanly between pages.

### 4. One repository keeps failing
**Shows as:** the same `stopped:` line on consecutive days.
**Do:** read the message.
- **"could not answer that batch"** repeatedly: GitHub times out on its long threads. The collector already asks for fewer at a time; leave it a day.
- **Not found:** the repository was renamed, moved or deleted. Check it on GitHub, then put the new name in `config/overrides.csv` with a reason.
- **INCOMPLETE:** the number of PRs collected does not match GitHub's total. It is held back from the site until the counts match (design spec R9). Run again; if it persists, a PR was probably deleted on GitHub and the row needs a look.

### 5. The export refused to publish
**Shows as:** `Not published: first pull requests changed from X to Y (more than 20%)`.
**Do:** find out why before forcing it.
- A fall usually means failed repositories (case 4) or a broken rule.
- A rise is expected after adding organisations or at the first full collection.
- When the change is understood and correct: `python -m mergeseason export --allow-big-change`.

### 6. A bot was counted as a person, or a rule changed
**Do:** add the account to `KNOWN_BOTS` in `mergeseason/rules.py` with a test, then:

```bash
python -m mergeseason rejudge           # recomputes every outcome from the stored pages; no GitHub calls
python -m mergeseason export
```

### 7. The database file is damaged
**Shows as:** `database disk image is malformed`, or `PRAGMA integrity_check` not answering `ok`.
**Do:** copy the newest file from `data/checkpoints/` over `data/mergeseason.db` and run the collection again. At most an hour of reading is repeated. Keep `data/pseudonym.key` with the database: without it, coded identifiers no longer match.

### 8. A maintainer asks for a correction or removal
- **Wrong repository:** `config/overrides.csv`, action `use`, with the reason.
- **Removal:** `config/overrides.csv`, action `removed`. The organisation stays listed as "Removed at the organisation's request", with no figures.
- Then run `export`, and note the change in the public change log.

## Never
- Never publish `data/`. It holds GitHub's original responses, which contain usernames.
- Never edit `config/periods.json` after collection has started.
- Never replace the reviewed `config/picks_<year>.csv` before a launch; corrections go in `config/overrides.csv`.
