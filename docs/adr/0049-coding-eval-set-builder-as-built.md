# ADR-0049: The coding eval set builder as built, for official-test sources

- **Status:** Accepted; how `filter` builds its sandbox plugin amended by [ADR-0051](0051-stage-plugin-secrets-from-the-node-environment.md); the kinds of source `collect` reads amended by [ADR-0052](0052-codeforces-source.md); how a git source is checked out amended by [ADR-0057](0057-leetcode-source-and-function-call-problems.md); what a source collects with amended by [ADR-0058](0058-coci-and-usaco-sources.md); when `filter` checkpoints amended by [ADR-0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md); when `collect` checkpoints amended by [ADR-0062](0062-collect-checkpoints-each-problem.md); how `collect` connects amended by [ADR-0065](0065-codeforces-routes.md)
- **Date:** 2026-12-08
- **Amends:** ADR-0042 (figures, difficulty, time limits, publishing) and ADR-0043 (the stages that exist, and where their kinds live).

## Context

ADR-0042 and ADR-0043 designed the post-release coding eval set and the stages that build it. The first part of the builder now exists in `distillery-domain-coding`: the sources with official tests (the ICPC-style packages of the 2026 Delft contests and of GCPC 2026), the `collect`, `filter` and `publish` stages, the eval suite that scores answers against the set, and the `coding` domain pack. Generated tests, and the sources that need them (Codeforces, AtCoder, CodeChef, LeetCode), come later with the `generate` stage.

Reading the real packages, and running their reference solutions, settled several points the design left open or got wrong. This ADR records them.

## Decision

### Sources

- A source is either a **contest archive** (an `https://` URL of the zip the Delft contests publish, with a zip per problem, `problems.yaml` and `contest.yaml`) or a **git repository** pinned to a commit, with the path of the contest's packages in it (GCPC 2026 in `mzuenni/kattis-export`). A git source may also be a `file://` repository, which the tests use.
- `collect` reads only the problems the archive's `problems.yaml` lists. The contest's date is the `start_time` of its `contest.yaml`. A git source gives the date in its params, since the export holds none.
- Fetching is polite as ADR-0042 asks: one request at a time, `robots.txt` honoured, a `User-Agent` naming the project. Nothing is cached between builds. A stopped `collect` fetches its sources again, which costs a minute or so for archives of a few hundred megabytes.
- A source that cannot be fetched does not fail the build. It is recorded as excluded, under the id `icpc-<contest>`, with the reason.
- Both package formats are read: the 2025-09 format of the Delft contests and the legacy format of the GCPC export. Problem ids are `icpc-<contest>-<problem>`.

### Exclusions

ADR-0042 excludes problems whose statement relies on a figure. This is replaced: a figure is removed from the statement, its caption and the text beside it are kept, a marker stands where it was, and the problem's record says `figure: true`. The eval labels each problem `figure=yes` or `figure=no`, so scores can be reported without them. Dropping them would shrink the official-test part of the set, which is small and the most reliable.

The other exclusions stand: interactive and multi-pass problems, problems without tests, packages that cannot be read, and problems the sandbox checks reject (below). Each excluded problem keeps its reason in the set. The near-duplicate check across sources waits for a second source family, since problems of different ICPC contests do not repeat each other.

### Difficulty

ADR-0042 records difficulty as the source states it. ICPC packages state none, so a source's difficulty is its **contest tier**, given in the source's params: FPC is `easy`; DAPC and BAPC Preliminaries are `medium`; BAPC and GCPC are `medium-hard`; NWERC is `hard`.

### Statements

LaTeX statements are converted to Markdown with pandoc 3, run with `--sandbox` so a statement cannot read files. The problem's name is the `#` title and its sections are shifted below it. The samples are appended as fenced blocks. A statement pandoc cannot convert excludes its problem. The builder image pins the pandoc release the tests run with.

### Judging

- A problem is judged by the ICPC default output validator, implemented in Python with its flags (case and space sensitivity, absolute and relative float tolerance), or by the package's own C++ validator.
- A package's validator flags are its `validator_flags` and the `output_validator_args` of the flag files in its `data/` directory (`test_group.yaml`, or the legacy `testdata.yaml`). When `data/` holds none, they come from the `test_group.yaml` keys of `generators/generators.yaml`, which BAPCtools turns into those files when it generates the tests; the Delft archives ship the generated tests without them. Flags that differ between test groups exclude the problem.
- A validator is compiled with g++ in the sandbox, with the package's validator sources and headers, and runs as `validator input answer feedback_dir arguments < output`. Exit 42 accepts and exit 43 rejects; its `judgemessage.txt` is the reason.
- A program runs on the tests in order and stops at the first that fails. Its verdict says which test failed and why: wrong answer, runtime error, time limit exceeded or output limit exceeded.

### Time limits

Sources set their limits for C++, and the Python references of ADR-0042 do not exist for every problem: the legacy packages state no limit at all, and derive it from their accepted solutions' run times. `filter` therefore runs up to three of each problem's Python reference solutions in the sandbox, with a generous 30 seconds per test, and sets:

- **When the source states a limit,** the Python limit is that limit times one factor for the whole set. The factor is the 90th percentile, across the problems with a stated limit and a passing reference, of the fastest passing reference's time over the source's limit, and never below 1. A problem whose fastest reference takes longer than its Python limit is excluded. A problem without a Python reference is kept, and its record says `reference_checked: false`.
- **When the source states none,** the limit is the package's time multiplier (`ac_to_time_limit`, or the legacy `time_multiplier`) times the slowest passing reference's time, as the package format derives it. Without a passing reference, the problem is excluded.
- Every limit is at least one second.
- A problem none of whose references pass, or whose validator does not compile, is excluded.

The factor, the percentile, the reference count and time, and the floor are params of `filter`.

### Stages and their outputs

- `distillery-domain-coding` provides the `collect`, `filter` and `publish` stage kinds (ADR-0037), each a process of its own built with `ModuleProgram`. Their params are part of the stage key, except how long they are expected to run and which sandbox plugin runs the programs.
- Each stage's output is a whole set, in the layout the published dataset has: `problems/` in gzip JSONL shards of 100 records, `tests/<problem id>.jsonl.gz`, `excluded.jsonl.gz` and, once published, `subsets.json`. Each stage reads its one input's set and writes its own, so the store holds each stage's output as ADR-0043 describes.
- `filter` loads its sandbox plugin from its params. For that, `load_plugin` and `PluginSection` move into `distillery.core.api`, since stage processes may import only the API.
- Asked to stop, `filter` checkpoints the references it has judged and judges only the others when it resumes. `collect` and `publish` start over; neither pays for anything twice.

### Publishing

- `publish` chooses the fixed subset by taking problems in turn from each source and difficulty, each in a seeded order, and the intermediate subset as the fixed subset's first problems (ADR-0048). It writes them to `subsets.json`, with a dataset card listing the counts by contest, difficulty, licence and figure, and each excluded problem with its reason.
- It uploads the set to the private Hub dataset in one commit, and records the repository and commit in its output. This replaces the shard-by-shard upload of ADR-0042: the stage runs on a Runpod pod, not on the user's machine, and the set built from official tests is a few hundred megabytes, which the pod's disk holds.

### The domain pack

The `coding` domain pack takes the dataset's repository and commit. It downloads the problems and the subsets on first use, then the tests of the fixed subset's problems only, and offers one eval suite, `fixed`. An answer's program is its last code block marked Python or not marked, or else the whole answer. The prompt states the time and memory limits, then the statement, and asks for one Python code block.

### The image

The `coding-builder` target of `images/Dockerfile` is the node image with pandoc, git and g++, the `local` sandbox and `distillery-domain-coding`. A config points `node.images` for `collect`, `filter` and `publish` at it.

## Consequences

- The set built from official tests is about 60 to 70 problems, from five contests. It is the reliable core of the set; the generated-test sources add the bulk later.
- Problems with figures are in the set. A report that leaves them out filters on the `figure` label.
- A problem kept without a Python reference may have a limit no Python answer can meet. Its record says so, and reports can leave such problems out.
- Training data also needs a `filter` stage (ADR-0043). Its kind is now taken by the coding set's builder, so the training-data filter must either run as a different stage kind or the two must share one program.
- The tests of `distillery-domain-coding` need pandoc 3 and g++ on the machine that runs them.
