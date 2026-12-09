# ADR-0057: LeetCode as a source, and problems whose solution is a class

- **Status:** Accepted
- **Date:** 2026-12-09
- **Amends:** ADR-0042 (how LeetCode problems are read, called and judged), ADR-0049 (how a git source is checked out), ADR-0054 (what the prompts give for such problems) and ADR-0055 (who votes, and the time limit of a problem whose source states none).

## Context

ADR-0042 reads LeetCode from the `doocs/leetcode` mirror rather than from LeetCode, gives LeetCode problems a `function` mode in which a solution is a method of a `Solution` class, and counts the mirror's reference solutions among those that vote on generated tests. Nothing built it yet: every problem the builder held was read from standard input and written to standard output.

Measured on 2026-12-09 at `doocs/leetcode` commit `d48ee9565dbee85b98dd8289ef4f85d3cd8a5527`:

- `solution/contest.json` lists every weekly and biweekly contest with its start (seconds since the epoch) and its four problems in order. `solution/result.json` holds every problem's English statement as HTML, whether it is paid, its URL, the path of its README and LeetCode's starter code in each language. Each problem's README (`README_EN.md`) has a `## Solutions` section with solutions in fenced code blocks, some of them empty placeholders. The repository is CC BY-SA 4.0. Checking out only these files takes seconds; the whole repository is several gigabytes.
- 62 contests started after 2026-02-27, with 248 problems. None is paid. Two are design problems, whose solution is a class other than `Solution` that a test constructs and then calls method by method. 26 statements have figures.
- Every one of the 248 problems' C++ starter code names its class and its methods with types the harness below reads. No `Solution` method among them returns nothing.
- Some statements hide an instruction to models in a span the reader does not see (`<span style="opacity: 0...">`), as Codeforces's do (ADR-0052).
- Of the 385 doocs Python and C++ solutions to these problems, 378 pass their statements' examples through the harness below. Three of the problems accept any valid answer, so their examples' answers are only one of several. The other failure is a Python solution that imports `sortedcontainers`, which LeetCode provides and the sandbox does not.
- LeetCode states no time limit, and its statements give no memory limit.

## Decision

### A problem's `call`

A problem whose solution is a class gets a `call` (`records.Call`), and the `mode` ADR-0042 named is not added: a problem without a `call` reads standard input as before. The call holds the class's name, its constructor's parameters (none for `Solution`), the methods tests call (one for `Solution`) with their parameter and return types, and LeetCode's starter code in each language.

A parameter's type is one of `int`, `long`, `double`, `bool`, `char`, `string`, `TreeNode`, `ListNode`, or a list of one of those, at any depth. A test's input is LeetCode's: each argument as a line of JSON or, for a design problem, the list of the calls' names, the constructor first, and the list of each call's arguments. A tree is LeetCode's level-order list with `null` for a missing child, and a linked list is the list of its values.

### The harness

To run a solution as a program, `harness.runnable` puts it between a driver and a call of it: `driver.py` for Python, after the imports LeetCode makes for Python solutions (the standard library's, with the builtin `pow` that `math` would hide), and `driver.hpp` for C++, followed by a `main` written for the call. Both drivers define `TreeNode` and `ListNode` as LeetCode does, read the input, make the calls and write the return values as tokens separated by single spaces: a list as `[`, its items and `]`, a string as JSON, a float to 17 significant digits, a boolean as `true` or `false`, nothing as `null`, a tree as its level-order list without trailing nulls, and a linked list as a list. A design problem's answer is the list of every call's return value, with `null` for the constructor and for methods that return nothing.

Because both languages write the same tokens, a problem with a `call` is judged by the default validator like any other. The judge, `agree`, `filter` and the eval suite wrap each program through the harness, and only there; the programs they keep and report stay as written.

### Reading LeetCode

A `leetcode` source takes the doocs commit (`revision`, a full SHA-1 or SHA-256 name) and, for tests, the repository's URL. It checks out `contest.json` and `result.json`, keeps the contests that started after `released_after` in start order, then checks out the READMEs of their problems.

- A problem's `call` is read from its C++ starter code. A paid problem, a type the harness does not read and a `Solution` whose method returns nothing (it changes its arguments in place) exclude the problem with the reason.
- The statement is the HTML converted to Markdown, with hidden spans removed. Its examples become the samples: each `Input:` is read by the parameters' names, and each `Output:` is written as the harness writes it.
- A problem's difficulty is its position in its contest: `easy`, `medium`, `medium-hard` and `hard` for its first to fourth problem.
- The memory limit is 1 GiB. The judge is the default validator, case-sensitive since LeetCode compares strings exactly, with an absolute and relative float tolerance of 10⁻⁵ when a method returns a `double`, as LeetCode's statements state it.
- A problem's references are the non-empty Python and C++ solutions of its README, in its order.
- Ids are `leetcode-<contest>-q<position>`. Credits name the contest, the position, the problem's URL and the README at the pinned commit. The licence says the statement is for evaluation only and the solutions are CC BY-SA 4.0.

### Git checkouts

The sparse checkout the ICPC git source of ADR-0049 makes (depth 1, no blobs fetched up front, only the paths it reads) moves into `git.py`, which the LeetCode source shares. It adds checking out more files into an existing checkout, so the LeetCode source fetches only the READMEs of the problems it reads.

### Generation and agreement

The prompts of `generate` and of the eval suite say, for a problem with a `call`, that the solution is a class LeetCode's judge calls and that it reads and writes nothing, name what comes before it, and end the problem with the starter code in the solution's language. The test kit's prompt adds the input and answer format above, so the generator prints LeetCode's input.

In `agree`, a problem's references vote with the teachers' solutions. A problem whose source states no time limit is no longer excluded: its solutions run under an assumed limit (`assumed_time_seconds`, default 2), times the language factors of ADR-0055, and `filter` then sets its Python limit to `time_multiplier` (3 for LeetCode) times its slowest passing Python reference. A generated problem's references become its Python voters, the source's references first. A problem that accepts any valid answer is judged by the checker its kit wrote, as ADR-0054 provides.

## Consequences

- `collect` reads LeetCode, and its problems go through `generate`, `agree` and `filter` like the contest sites'.
- A Python solution that imports `sortedcontainers` fails in the sandbox, so a doocs reference that uses it does not vote, and a model's answer that uses it fails. Adding the package to the sandbox's Python would fix both.
- A LeetCode problem's time limit comes from the doocs Python solutions, not from LeetCode, so it may be looser or tighter than LeetCode's own.
- LeetCode's statements are for evaluation only, like the contest sites'.
