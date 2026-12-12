# ADR-0062: `collect` checkpoints each problem it reads

- **Status:** Accepted
- **Date:** 2026-12-12
- **Amends:** ADR-0049 (`collect` starts over when it resumes) and ADR-0061 (which stages keep a work log).

## Context

ADR-0049 let `collect` start over when it resumes, on the grounds that it pays for nothing twice. That held while its sources were a few contest archives. Since ADR-0052 and ADR-0056, its contest sites are fetched one problem page at a time, `REQUEST_SECONDS` apart, and AtCoder and CodeChef alone list well over a thousand problems after a recent release date. The stage then takes hours, and the node it runs on costs money for each of them. A stage that starts over after a stop, a lost node or the end of its node's time limit pays for those hours again, and one longer than its node's time limit never finishes.

## Decision

- `collect` keeps a `WorkLog` (ADR-0061) with one record per problem read: the candidate, whose tests it writes in its output's tests directory, which the log checkpoints with it, or the problem's exclusion. Its params gain `checkpoint_interval` through `CheckpointedParams`.
- A source yields each problem of a contest site as an `Unread`: the problem's id and how to fetch it, fetched only when the stage reads it. `distillery.domains.coding.sources.collect` takes the ids already done and skips them before fetching, so a resumed `collect` fetches no problem page it has already read. Problems a source reads without a request, such as those of an ICPC package or a git repository, and the exclusions it knows without fetching, are skipped the same way.
- A resumed `collect` still reads each source's lists of contests and problems again, and downloads each contest archive again, so that it finds the problems it has not read yet.

## Consequences

- A lost or stopped node loses at most `checkpoint_interval` of fetching, and `collect` can run longer than one node's time limit by resuming.
- A resumed `collect` repeats the requests for its sources' lists, a few per source for most and one per contest for CodeChef.
- A problem read before a stop keeps what its page said then, even if the site changes it before the stage resumes.
