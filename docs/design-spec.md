# MergeSeason: design spec (v3, 1 Dec 2026)

*v2 (30 Nov 2026) followed the expert review. v3 records four changes made while building, each marked "Changed 1 Dec 2026" where it applies.*

**What this is:** the exact rules the code must follow, written before any code. My test cases are written against these rules. If a rule is unclear or wrong, it gets fixed here first.

**The one question:** when a person opens their first pull request in a GSoC organisation's repository, what happens to it in the next 30 days, and is the answer different for PRs opened during the GSoC application period?

**What the pilot showed, and how far to trust it:** in 8 repositories with first PRs in both periods, 7 had a lower 30-day merge rate for first PRs opened in February to April 2026. Averaging the repositories equally, 35% against 45%. One repository reversed. It is one season, 8 repositories, and only 3 had 10 or more first PRs in both periods. It is a direction to test on the full data, not a finding.

---

## 1. Rules

### R1 · Which pull requests are studied
- PRs opened in the **last 24 months** in the chosen repositories (section 2).
- Only PRs **at least 30 days old** are counted, and every outcome is judged **as it stood 30 days after the PR was opened**. A PR merged on day 45 counts as "open at day 30". This gives old and new PRs the same chance.

### R2 · Who is a person
A PR or comment is treated as automated when its author:

- has account type "Bot", or a name ending in `[bot]`
- has a name ending in `-bot`, `_bot`, `-robot`, `-ci` or `-automation`
- is on the known list (dependabot, renovate, github-actions, pre-commit-ci, codecov, coderabbit, easycla, k8s-ci-robot, sympy-bot, and others added as found)

Before publishing, I review the **50 most frequent commenters** in the whole dataset by hand and add any bots the rules missed.

A deleted account ("ghost") is **unknown**: left out of every rate, and counted on the Method page.

### R3 · What a first PR is
The **earliest pull request that author ever opened in that repository**, found from the repository's PR history.

- GitHub's own "first-time contributor" label is **not** used. It shows today's status, so it disappears once a PR merges.
- **Known limit, stated on the page:** a first PR is not always a newcomer. It includes staff joining a project and people who contributed before by other routes. The Method page also reports the figures for a person's first PR across all of an organisation's scored repositories.
- **Very large repositories:** history is read back to the first PR where the repository has up to 600,000 PRs (raised from 60,000 on 1 Dec 2026, when the lower limit was found to cut into the study window of the two busiest repositories; all 128 are now read in full). Above that, the newest 600,000 are read and the row is marked "partial history: someone who last contributed long ago may be counted as new".

### R4 · Outcomes at day 30
Every first PR falls into exactly one of these, judged at day 30:

| Outcome | Rule |
|---|---|
| **Merged** | GitHub recorded a merge by day 30 |
| **Closed by its author** | Closed unmerged by day 30, by the person who opened it |
| **Closed by someone else** | Closed unmerged by day 30, by another person or a bot |
| **Open, with a reply** | Still open at day 30, and a person other than the author had commented or reviewed |
| **Open, no reply from a person** | Still open at day 30, with no comment or review from a person other than the author |

A separate figure is also reported:

- **Reply within 7 days:** a comment or review from a project member within 7 days of opening. A project member is someone GitHub labels owner, member or collaborator, **or anyone who merged a pull request in that repository during the 24 months**. (Changed 1 Dec 2026. GitHub's label alone is not reliable: it shows "contributor" for maintainers whose organisation membership is private. In ArduPilot, five of the six people merging were labelled that way.) The page also gives the figure for a reply from any person. If the PR began as a draft, the clock starts when it was marked ready. Drafts never marked ready are counted separately and left out of the reply figure.
- Comments are read until the first one from a person other than the author, so a thread that starts with bot comments is not mistaken for "no reply".

**Cut from v1:** counting PRs that were closed but committed another way. Matching commits to PRs reliably is hard, and a wrong match counts a rejection as a success. Repositories that work this way are handled by R8.

### R5 · Application period
- **Application period** = from the day Google announces the accepted organisations to the proposal deadline, from GSoC's published timeline for each year. **These dates are fixed and written into the config before any data is collected.**
- An organisation's PRs count as "in the period" for a year only if the organisation was accepted that year.
- Every outcome is reported for the whole window, in the period, and outside it. The Findings page also shows every figure **by calendar month for both years**, so readers can see the shape for themselves.
- The same figures are reported for **established contributors** in the same repositories, as a comparison: PRs from people whose first PR in that repository was opened at least 180 days earlier. (Changed 1 Dec 2026. "Any PR that is not a first PR" was wrong: it counted an applicant's second and third PR of the same season, and applicants often start before the period opens.)
- **Whether first PRs dropped more than established contributors' PRs** is tested directly, as the ratio of the two odds ratios in the repositories where both can be compared. (Added 1 Dec 2026. Both groups can drop in the period; the comparison of the two is the real question.)
- **How the comparison is made:** inside each repository first, then combined (equal-weight average, and a Mantel-Haenszel test). The pooled total across all repositories is never the headline, because one busy repository can dominate it. The result is also published with the largest repository removed.
- **Wording:** "first PRs opened in the application period were merged less often". Never "because of".

### R6 · Whether outside PRs are accepted
- Read from the repository setting (`pullRequestCreationPolicy`).
- "Collaborators only" is shown in grey as "Not accepting outside pull requests (maintainer's choice)".
- A missing value is shown as **"Not known"**, never as "open".

### R7 · Small numbers
- Every figure is shown as a count ("7 of 12").
- **A percentage is shown only when there are 10 or more first PRs.** Below that, the counts appear with "Too few to give a rate".
- On the Findings page, rates carry a 95% range (Wilson interval).
- **The table is alphabetical and cannot be sorted by any rate.** Search and technology filters are the only ways to narrow it.

### R8 · Repositories that are not scored
Checked in this order. The first match decides.

| Case | How it is detected | What the page shows |
|---|---|---|
| Archived | GitHub marks it archived | Not listed |
| Fork | GitHub marks it as a fork | The parent is used if it belongs to the same organisation |
| Mirror | Issues are off and the description says "mirror", or the description starts "mirror of" | "Mirror: the project lives elsewhere" |
| Not code | Name or topic marks a website, docs, ideas list, GSoC application or event repository | Skipped by the picker |
| Merges outside GitHub | At least 20 closed PRs from people in the last year, and fewer than 5% recorded as merged | "This project merges outside GitHub, so its figures are not shown" |
| Quiet | No merged PR in the last 90 days | "No merges in the last 90 days" |

### R9 · When GitHub does not answer
- A value that could not be read is **missing**, never zero and never "no". The page shows "Not available".
- For each repository, the number of PRs collected must equal the total GitHub reports. If not, the repository is marked incomplete and not published.
- If a run's totals differ from the previous run by more than 20%, yesterday's data stays live and I get the failure email.

### R10 · What is published
- Our files contain **no usernames**. Evidence files hold PR numbers.
- **Stated plainly on the page:** a PR number leads to a public GitHub page that shows who opened it. The evidence is there so anyone can check the counts, and it lists only what is already public.
- No list of "best" or "worst" organisations.
- Every row names the repository the figures come from.
- An organisation removed at its maintainers' request stays in the list as "Removed at the organisation's request", with no figures.

---

## 2. Choosing repositories

1. **Start from GSoC's official list** of accepted organisations and each one's source-code link.
2. **Link to one repository:** use it, after the checks in R8.
3. **Link to a GitHub organisation:** take its repositories that pass R8 and rank them by pull requests from people in the last 12 months. **v1 uses the top one, if it had at least 20.** More repositories per organisation come later.
4. **Umbrella organisations** (for example NumFOCUS, the Python Software Foundation, Apache): marked "Umbrella organisation: see its member projects" and not scored in v1.
5. **Not on GitHub:** listed as "Code is not on GitHub, so it is not covered".
6. **Overrides file** (`config/overrides.csv`): a hand-kept list that replaces or removes the pick for an organisation, with a reason on each line. **I review the pick for every organisation once before the first collection** (about 150 picks). The pilot picked a website for one organisation, so this check is needed.

---

## 3. Data design

### Collection
- **Pass 1, light:** every PR in the repository's history, newest first: number, author, date opened, state, merge and close dates, and who merged it. About 1 API point per 100 PRs, capped at 6,000 pages per repository (R3). The collector saves its place and resumes.
- **Pass 2, detailed:** **first PRs** in the 24-month window that are at least 30 days old: who closed it, the draft and ready events, lines changed, and comments and reviews (author, author's role, time) up to the first from a project member. (Changed 1 Dec 2026 from "every PR in the window". First PRs are about one in nine, and the comparison group needs only the merge date, which pass 1 now reads. Reading every PR in detail took about nine times as long; it remains available as an optional pass.)
- **Each day:** pass 1 re-reads back to the oldest PR whose day-30 answer was not yet final, and pass 2 reads the first PRs that have reached day 30 since the last run.
- **Budget:** the first collection runs on my laptop: about four hours with two collectors, which is as much as GitHub's limit of 5,000 requests an hour allows.

### Where things live
| What | Where | Why |
|---|---|---|
| Code, the site, the published JSON and CSV | A **public** repository | Free GitHub Pages; open for checking |
| The database and stored API pages | A **private** repository, as dated compressed release files (last 7 kept) | They contain usernames, so they are never public |

In the database tables, usernames are replaced by keyed pseudonyms. The stored API pages keep the original text and stay private.

### Database (SQLite)
| Table | Holds |
|---|---|
| `orgs` | GSoC name, slug, years accepted, source link, tech tags, status (scored, umbrella, not covered, removed) |
| `repos` | Owner and name, organisation, flags from R8, PR policy, PR total, partial-history flag |
| `prs` | Repository, number, author (pseudonym), author kind, opened, ready, merged, closed, closed by (author, other, bot), state at day 30, first-PR flags, first reply time and replier's role, lines changed |
| `raw_pages` | The stored API responses |
| `runs` | Date, duration, API points used, row counts, pass or fail |

### Files the website reads
| File | Contents |
|---|---|
| `orgs.json` and `orgs.csv` | One entry per organisation: status, repository, and for each of "whole window", "in the period", "outside it": first PRs and the five outcomes of R4, reply within 7 days, plus PR policy and flags |
| `findings.json` | The within-repository comparison, the monthly figures for both years, returning contributors, the version without the largest repository |
| `evidence/<org>.json` | The PR numbers behind each count, loaded only when a visitor asks |

Every file carries a schema version and the time it was generated. CSV cells that begin with `=`, `+`, `-` or `@` are escaped.

### When a run fails
GitHub emails me. A one-page runbook covers the cases: token expired, API limit reached, job over its time limit, validation failed. The token's expiry date goes in my calendar.

---

## 4. Checks before anything is published

| Check | Who |
|---|---|
| Test cases for every rule in section 1, written in plain English and turned into automated tests | Me (cases), Claude (code) |
| **15 PRs from each of the five outcomes** (75 in all), picked at random and checked by hand against GitHub | Me |
| The 50 most frequent commenters reviewed for bots | Me |
| The repository pick reviewed for every organisation | Me |
| Collected PR count equals GitHub's total, for every repository | Automatic |
| The period comparison repeated with each repository left out in turn | Automatic |
| Rough sanity checks against two outside sources: ecosyste.ms (people with exactly one commit in a year) and the published CNCF first-timer study. Both measure something slightly different, so only large disagreements are followed up | Claude |
| The page sent to the maintainers of 30 organisations, with two weeks to reply before the public launch. Replies are counted and corrections applied | Me |

---

## 5. Trial with students (late January to February)

**Purpose:** find out whether the page changes what applicants do. It is a trial, not a proof.

- **Who:** 15 to 20 students from my GDG chapter who plan to apply to GSoC 2027.
- **Consent:** a short form saying what is recorded and that only totals are published. Joining is optional.
- **What is recorded:** which organisations they considered before and after seeing the page; links to PRs they open (optional); three questions at the end.
- **What is reported:** how many changed their shortlist and why; of the PRs they opened, how many got a reply within 7 days, next to the usual figure for those repositories; what they found unclear.
- **Written down in advance:** with 15 to 20 students this can only show a direction. It is reported as "N of M", with no claim of proof.
- **Not recorded:** phone numbers, grades, or anything beyond the form.

---

## 6. Out of scope for v1

Issue lists and claim detection, skill matching, a prediction model, compare views, CLA and onboarding details, GitLab organisations, more than one repository per organisation, member projects of umbrella organisations, PRs that landed outside GitHub.

---

## 7. Planned additions (agreed 1 Dec 2026, not built yet)

Nothing here is built until the data review is finished. Every addition goes in the opened row for an organisation, not in the main table, so the table stays at four columns.

### 7.1 Agreed for launch

| Addition | Source | Notes |
|---|---|---|
| Official links: ideas list, website, contributor guide, where to say hello | Google's list (183, 183, 174, 183 of 183) | Shown as given. A missing link reads "Not given in Google's list" |
| Tagline under the name | Google's list (183) | Text only |
| Filters by technology and by category | Google's list (183 each) | |
| AI-policy slot | Google's field is empty for all 183 | Reads "Not stated in Google's list". Filled only with a link the organisation gives us. We never summarise a policy |
| Typical size of a merged first PR | Collected | Median lines changed, shown only with 10 or more merged first PRs (R7) |
| Typical time to first reply | Collected | Median days, same minimum |
| Came back | Collected | Share of people with a merged first PR who opened a second PR within 180 days. Only for first PRs old enough to have had 180 days |
| 2025 next to 2026 | Collected | Only for organisations accepted in both years |

**Dropped:** easy, medium and hard labels (our opinion, not a measurement), and advice text per organisation.

### 7.2 Examples of merged first PRs (after the maintainers have had their say)

The evidence files already list every PR number behind every count (R10), so this adds no new exposure of who opened what. It adds three other risks: attention on a few individuals, students copying what they see, and students commenting on old PRs. The limits:

**Which PRs can be shown**
1. Merged, a first PR by a person, and opened at least 60 days ago.
2. The author is not a project member (R2's test), so a new employee's first PR is never offered as a newcomer example.
3. Lines changed lie between the lower and upper quartile of that repository's merged first PRs, and are at least 10. This keeps out one-line typo fixes and unusually large PRs.
4. Checked on GitHub when picked and on every daily run: still exists, still merged, conversation not locked, no label that marks it invalid or spam, and no later PR in the repository titled as a revert of it. A PR that fails is dropped the same day.
5. The repository has at least 10 PRs that pass 1 to 4. With fewer, no examples are shown, so no one is picked for lack of choice.
6. Repositories that merge outside GitHub (R8) show no examples.

**How they are picked**
7. A fixed rule, the same for every repository: the three most recent that pass. No hand picking, and it is said on the page.
8. One example per person across the whole site.
9. Picks change only when one is dropped, so the same three are not rotated in and out.

**How they are shown**
10. The PR number only. No title, no author, no text taken from the PR.
11. The label reads: "Three first pull requests that were merged. They show what got through, they are not templates. Please do not comment on them."
12. Links carry `rel="noopener noreferrer"`.
13. Only merged PRs are ever offered as examples. There is no "examples that failed".

**Removal**
14. The author or a maintainer can ask for a PR to be removed through the correction form. No reason is needed.
15. Removed PRs go in a list kept in the **private** repository, so a removed PR is never picked again and the public repository does not show what was removed.
16. A maintainer can switch examples off for their whole organisation.
17. The feature goes live only after the two-week maintainer reply period in section 4, and the outreach message describes it.

**What these limits cannot do** (said plainly so nobody assumes otherwise): no rule can read a conversation and tell whether it is one the author would be glad to have pointed at, and nothing stops a visitor commenting on a public PR. The removal route and the maintainer switch are the answer to both.

### 7.3 Under discussion

Ideas from looking at the site as an applicant, a working professional, a maintainer, a student organiser and a sceptical reader. None is agreed.

- **2027 list day:** when Google announces the 2027 organisations, add the new ones within days and mark which organisations returned.
- **Accepted before:** which of 2025 and 2026 an organisation was accepted in, shown as a fact, with no forecast.
- **How busy it gets:** first PRs from new people during the period, next to the number of GSoC projects the organisation had that year. Needs the project counts from Google's archive, not yet checked.
- **Start before the rush:** per organisation, the period next to the rest of the year, only where the numbers are large enough.
- **People who merge:** how many different people merged a PR in the window.
- **The repository's own pages:** its CONTRIBUTING file and its "good first issue" page.
- **A line from the project:** one sentence the maintainers supply, shown as theirs.
- **One page per organisation** with its own link, which also gives shareable links.
- **Shortlist and compare:** saved in the browser, two or three organisations side by side, printable.
- **What a merge rate is not:** a plain statement that it is not the chance of being selected for GSoC.

### 7.4 What the research on 1 Dec 2026 found

**Sources checked**
- Google's archive (`/api/archive/programs/<year>/`) is public for 2016 to 2026. It gives the organisations of each year and every completed project with its organisation. Project counts matched 228 of our 229 repository-years. 2026 had 15,232 applicants and 1,127 projects.
- GitHub's community profile gives each repository's CONTRIBUTING file and pull request template; the label list gives its beginner labels. One request each per repository.
- Google's contact fields include personal email addresses. **Only chat and mailing-list links are shown, never an email address.** 149 organisations give a chat link and 123 a mailing list.
- Only 38 of 1,096 project records in 2026 link to a GitHub pull request, so "did the people who were selected contribute early?" cannot be answered from public data. Dropped.

**What other sites already do** (so we do not rebuild it): FindMyGSoC has filters, a shortlist, side-by-side compare, a list of good first issues and a proposal editor. gsocorganizations.dev has years of participation and project counts per year. GSoC Organizations Guide has a library of accepted proposals. None of them reports what happens to pull requests. **Shortlist, compare and proposal tools are therefore dropped from our plan**; filters stay because the lookup needs them.

**Whether our data is large enough**
- 106 of 128 repositories have 10 or more merged first PRs (size, reply time, came back). 65 have 30 or more.
- 106 have 10 or more judged first PRs inside the period, 84 have 20 or more (period next to the rest of the year).
- Every judged first PR has its size. 23 repositories have only one or two people who merged a PR, and one has none.
- First PRs in the period per GSoC project runs from 0 to 260, median 3.5. The top is repositories that are busy all year, so a plain ratio misleads. **The figure to show is the surge:** first PRs per week in the period against that repository's usual week, with the project count next to it as a separate fact.

**Added to the list for launch:** times accepted since 2016; number of completed projects in 2025 and 2026 with a link to the organisation's archive page; the surge; people who merge; CONTRIBUTING and pull request template links; one section on the Findings page on what merged first PRs have in common across all repositories (size, draft or not, speed of first reply), if the review shows a clear pattern.

### 7.5 The day Google announces the 2027 organisations (planned, not built)

Google's 2026 list came out on 19 Feb 2026, the first day of that application period. The 2027 list should come at the same point, which is also when most applicants will first open this site. What they need that day is the 2027 list, with figures from the last two seasons.

**What the site shows from that day**
- The list becomes the 2027 organisations.
- An organisation we already hold keeps its figures and gains "2027" in its accepted years.
- An organisation new to us shows "Figures are being collected" with its official links, and gets figures within about two days.
- An organisation in 2026 but not in 2027 leaves the list. Its figures stay in the dataset and in the findings.
- Nothing is said about how first PRs are doing in the 2027 period itself. A PR is judged 30 days after it is opened, so the first 2027 figures cannot exist before late March, and the period comparison stays on 2025 and 2026 until the 2027 period has closed and aged 30 days (early May).

**Steps on the day** (each can be run again safely)
1. `orgs --year 2027 --refresh` reads the new list. If Google's format has changed, the command stops and says so.
2. `pick --year 2027` chooses repositories. Picks already reviewed for 2026 are carried over unchanged; only organisations new to us are picked afresh.
3. I review the new picks, as in section 2. Expected: 30 to 50.
4. `collect --all --year 2027` reads the new repositories. At the usual pace that is a few hours, or overnight if one of them is very large.
5. `facts --year 2027`, then `export --year 2027`. The export guard is told to expect a different list this once.
6. The checks in section 4 are run on the new repositories before their figures show: count against GitHub, the bot screen, and a sample re-derived through the second interface.

**Code this needs before February**
- `pick` carries reviewed picks from the previous year.
- Accepted years include 2027 from the live list, separately from the years that have a period to compare.
- A "being collected" status for a picked repository that is not finished, in place of "Not available".
- The "Past GSoC projects" link and the archive years take the year from the data, not from the code.
- A rehearsal in January: the whole procedure run against the 2026 list as if it were new, with a handful of repositories removed from the database first.

**Open question for the owner:** whether an organisation dropped from the 2027 list should stay visible, marked "Not in GSoC 2027", or leave the list as written above.

### 7.6 Check against an outside study (2 Dec 2026)

The CNCF first-timer study (officialasishkumar/firstmerge, 77 projects, PRs opened 24 May 2025 to 24 May 2026) shares two repositories with us. Our figures for the same dates, with its figures in brackets:

| Repository | First PRs | Merged | Never answered by a person | Middle wait for a reply |
|---|---|---|---|---|
| meshery/meshery | 686 (689) | 65% (64%) | 16% (18%) | 2.0 h (1.8 h) |
| kubevirt/kubevirt | 117 (136) | 32% (34%) | 21% (19%) | 16.4 h (17.3 h) |

The two studies were built separately and agree closely. The kubevirt count differs because we call a PR "first" only from the full history, which is stricter. That study also finds what our Findings page reports: smaller first PRs are merged more often (63% under 10 lines, 32% at 500 or more), and those never answered are almost never merged. The ecosyste.ms comparison in section 4 was not made: it counts people with one commit in a year, which is too far from a first pull request to test anything here.
