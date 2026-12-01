# MergeSeason

What happens to first pull requests in Google Summer of Code organisations, and whether it differs during the application period.

**Status: in development. No figures are published yet.** The first collection is being checked by hand; the data files will be added here once those checks are done.

Not affiliated with Google or Google Summer of Code.

## What it measures

For each GSoC organisation's main repository, MergeSeason finds every person's first pull request and records what had happened to it 30 days after it was opened:

- merged
- closed by its author
- closed by someone else
- open, with a reply from another person
- open, with no reply from a person

It reports these for the whole 24-month window, and separately for pull requests opened in the application period: from the day Google announces the accepted organisations to the proposal deadline.

The exact rules are in [`docs/design-spec.md`](docs/design-spec.md).

## What it is not

- **Not a ranking.** Organisations are listed alphabetically and cannot be sorted by any rate.
- **Not anyone's chances.** The figures describe past pull requests from other people.
- **Not the whole picture.** Only GitHub activity is counted. Many projects discuss work in chat or on mailing lists.

## Run it

Requires Python 3.11 or later. For local runs, the [GitHub CLI](https://cli.github.com/) must be signed in; a `GITHUB_TOKEN` environment variable is used instead when set.

```bash
python -m pytest                 # the rule tests
python -m mergeseason orgs       # fetch Google's list of organisations
python -m mergeseason pick       # choose one repository per organisation -> data/picks_2026.csv
python -m mergeseason collect --repo OWNER/NAME   # read one repository's pull requests into data/mergeseason.db
python -m mergeseason collect --all               # every scored pick; a stopped run carries on where it left off
python -m mergeseason report                      # the counts for everything collected so far
python -m mergeseason findings                    # the period comparison
python -m mergeseason export                      # the files the site reads -> site/data/
python -m mergeseason rejudge                     # recompute outcomes from stored pages after a rule change
python -m http.server -d site                     # preview the site at http://localhost:8000
```

Run `collect --all` again each day: it reads new pull requests, state changes, and first pull requests that have reached day 30. Two collectors can share the work with `--shard 1/2` and `--shard 2/2`. What to do when a run fails is in [`docs/runbook.md`](docs/runbook.md).

The database and its pseudonym key stay in `data/`, which is never committed: the stored GitHub responses contain usernames.

`config/overrides.csv` replaces or removes any pick, with a reason on each line.

## Who did what

Designed, specified, validated and run by Murthy Roshan. The code was written by an AI assistant (Claude) to that specification.

## Earlier work this builds on

- Hoshikawa et al., "A Longitudinal Analysis of Good First Issue Practices" (2026), arXiv 2604.27532
- [officialasishkumar/firstmerge](https://github.com/officialasishkumar/firstmerge): first-time contributors in 77 CNCF projects
- [git-into-gsoc](https://github.com/anandkaranubc/git-into-gsoc): choosing organisations and issues
- CHAOSS, "Time to First Response"

## Licence

Code: MIT, see [`LICENSE`](LICENSE). Published figures, once released: CC BY 4.0.
