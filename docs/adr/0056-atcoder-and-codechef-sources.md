# ADR-0056: AtCoder and CodeChef as sources of the coding eval set

- **Status:** Accepted
- **Date:** 2026-12-09
- **Amends:** ADR-0042 (which AtCoder problems are read, how CodeChef is read, and caching) and ADR-0052 (what the contest sites share).

## Context

ADR-0042 lists AtCoder and CodeChef among the sources of the post-release coding eval set, excluding AtCoder Daily Training, which reuses older problems, and AtCoder Heuristic Contests, which are scored rather than judged. Neither site publishes tests, so their problems get generated tests, as Codeforces's do (ADR-0052, ADR-0054, ADR-0055). This ADR records how `collect` reads them, and what reading the real sites settled.

Measured on 2026-12-09:

- AtCoder has no API. AtCoder Problems (`kenkoooo.com/atcoder/resources/`) publishes every contest with its start, which problems each contest used, each problem's name and, for most problems, an estimated difficulty. 1,720 problems were first used by a contest that started after 2026-02-27. Most are from the AtCoder Weekday Contest (`awc`) series, which has no estimates.
- AtCoder's task pages state the time and memory limits, the score and the statement in Japanese and, for most contests, in English (`span.lang-en`). JOI's qualifying rounds, which AtCoder hosts, have no English statement. `robots.txt` allows the task pages and shuts out the crawlers that gather training data (`Google-Extended`, `Applebot-Extended`).
- CodeChef's `robots.txt` disallows its problem pages, but its site is built on a JSON API under `/api/` that lists past contests, each contest's problems or its divisions' contests, and each problem's statement in parts (statement, input and output formats, constraints, subtasks, samples with their explanations), its time limit, its difficulty rating and the date CodeChef added it. A problem two divisions share is listed by both. The weekly DSA challenges reuse problems added years earlier. The API does not state the memory limit, and refuses problems of some contests (web development, placement practice) with `403`.

## Decision

### What is shared

Codeforces, AtCoder and CodeChef publish statements and samples but no tests, so they share one module (`contest_sites`):

- A problem is read into a `Page` (statement, samples, time and memory limits, judge), which becomes a candidate whose tests are generated, with its samples as its only tests until `agree` makes the rest.
- A problem's difficulty is the band its rating, estimate or score falls in; above the last band it is `hard`.
- The judge is the default validator, with the float tolerance the output section states as a power of ten (ADR-0052).
- A statement that says its problem is interactive excludes it, as does a site's own interactive tag.
- A problem that cannot be fetched or read, or that the set does not take, is excluded with the reason. A site raises the reason, and the shared reader records the exclusion.

The fetching every site shares also moves into `web.py`: a `Site` reads `robots.txt` once, pauses 2 seconds before each request, and turns a failed request or a reply that is not the JSON expected into the source's error.

### AtCoder

- An `atcoder` source takes no params and reads every contest, not only ABC, ARC and AGC.
- It reads AtCoder Problems's four lists. A problem's date is the start of the first contest that used it, so a problem a later contest reuses keeps the date it was first published, and is read from its task page in that first contest. This replaces excluding Daily Training by name.
- Problems of heuristic contests (an id starting `ahc`, or a title that says heuristic) are excluded. So are interactive problems, problems without an English statement and problems whose page cannot be read.
- Each task page is read in English: the limits from its header, the score, and the English part converted with pandoc. A sample's input and output become a test, and what follows a sample's output, which explains it, goes under the statement's Note heading.
- Difficulty comes from the estimated difficulty: up to 400 is `easy`, up to 1200 `medium`, up to 2000 `medium-hard`, and above that `hard`. A problem without an estimate, such as every `awc` problem, takes the band of its score: up to 200 points is `easy`, up to 300 `medium`, up to 400 `medium-hard`, and above that `hard`. A problem with neither is excluded. JOI's problems, scored 100 points each, come out `easy` this way when they have no estimate.
- Ids are `atcoder-<contest>-<index>`, in lower case. Credits name the contest and the task page.

### CodeChef

- A `codechef` source takes no params. It is read through CodeChef's API, which its `robots.txt` does not cover.
- It pages through the past contests, newest first, until it reaches one that started on or before `released_after`, then reads the contests after it, oldest first. A contest split into divisions is read through each division's contest, and a problem two divisions share is read once.
- A problem CodeChef added on or before `released_after` is excluded as reused, whatever contest uses it now. So are interactive problems (by tag or by what the statement and formats say), problems without a difficulty rating yet, problems the API gives no statement parts for, and problems the API refuses. A problem refused with `403` is in a restricted contest and is excluded as not public; any other failed read is excluded as one that cannot be fetched (amended 2026-12-17).
- The statement is assembled in Markdown from the parts the API marks as shown, under the Input, Output, Constraints and Subtasks headings, with the samples' explanations under Note, and converted with pandoc's CommonMark reader, which reads CodeChef's lists as CodeChef shows them.
- Difficulty comes from the difficulty rating, in Codeforces's bands (ADR-0052). The time limit is the API's. The memory limit is 1.5 GiB, the limit CodeChef's FAQ gives and its problem pages show, since the API does not state it.
- Ids are `codechef-<contest>-<code>`, in lower case. Credits name the contest and the problem's page.

### Caching and licence

Nothing is cached, as for the other sources (ADR-0049, ADR-0052); ADR-0042's call for caching is withdrawn. Neither site allows its statements to train models, so each record's licence says it is for evaluation only, as Codeforces's does.

## Consequences

- `collect` reads AtCoder and CodeChef, and their problems go through `generate`, `agree` and `filter` like Codeforces's.
- An AtCoder source makes about 1,700 page requests for this cutoff, nearly an hour of pauses. A CodeChef source makes a few requests per contest and one per problem.
- Statements of all three contest sites are for evaluation only. A later training-data builder must not draw on them.
- Rendering a statement now replaces every span by its contents, for every source, so no pandoc attributes reach the Markdown.
