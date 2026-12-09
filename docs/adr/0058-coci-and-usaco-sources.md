# ADR-0058: COCI and USACO as sources with official tests

- **Status:** Accepted; the exclusion of problems that accept any of several answers superseded by teacher-written checkers in [ADR-0059](0059-teacher-checkers-for-official-tests.md)
- **Date:** 2026-12-09
- **Amends:** ADR-0042 (which olympiad sources the set reads first, how their problems are graded and how hard they are) and ADR-0049 (what a source is given to collect with).

## Context

ADR-0042 lists USACO, COCI and the olympiads among the sources that publish their test data, and ADR-0049 built only the ICPC-style packages among them. Measured on 2026-12-09:

- COCI (`hsin.hr/coci`) lists the current season's contests on its front page and each earlier season on an archive page. Each contest links its tasks as one PDF, its test data as a zip with a directory per task, and its solutions as a zip with a file per task, in C++ and often in Python. The statements exist only as PDFs. Each page after the first has a header with the task's name, time limit, memory limit and score; examples sit side by side in two columns, and some pages carry a decorative image right of the text. Read as below, the contests held after 2026-02-27 give 14 tasks.
- COCI's `robots.txt` carries `Content-Signal: search=yes,ai-train=no,use=reference`.
- USACO (`usaco.org`) has no index of its contests. Each contest has a results page (`season26open`, `season26contest1results`, ...) that lists each division's problems, each with its page and its test data, a zip of numbered `N.in` and `N.out` files whose first test is the first sample. A problem's page states the default limits of 2 seconds and 256 MB, or others in a note. Of the 2025-26 season, only the US Open (2026-03-28, one division, 3 problems) started after 2026-02-27. USACO's `robots.txt` carries no content signal.
- Neither site publishes a checker for a problem that accepts any of several answers, and both score some problems by subtask.

## Decision

### Reading PDFs

`pdf.py` reads a PDF with pdfminer.six into lines and images in reading order. Text set smaller and raised or lowered becomes math (`$10^{9}$`, `$A_{i}$`). An image that starts right of the page's middle is an illustration and is dropped, as an ICPC statement's illustration is; any other becomes the figure marker of ADR-0049. A bold line set larger than the body is a heading, a line of several fragments or in a monospaced font starts a code block that keeps its columns, and a wider gap than usual starts a paragraph. Reading the PDF locally keeps the statement free of a model's rewriting and costs nothing.

### COCI

A `coci` source reads the seasons newest first, until one held a contest on or before the release. A contest that publishes no tasks or no test data yet is excluded. A task's statement is its pages without header and footer, with its examples replaced by the samples its test data holds and their clarifications kept as a note. Its tests are the rest of its test data, its reference is its Python solution if it has one, and its time and memory limits are the header's. Its difficulty is its position in its contest: `easy`, `medium`, `medium-hard`, then `hard` for the fourth onward. Its licence says it is for evaluation only, as COCI's content signal asks. Ids are `coci-<season>-contest<n>-<task>`.

### USACO

A `usaco` source takes the contests it reads as a list of results pages with the day each started, since the site has no index to find them by. A contest that started on or before the release is excluded whole without being fetched. A problem's statement keeps its sections without its samples and limit note, and the text after each sample becomes that sample's note. Its tests are its test data, its limits the defaults or the note's. Its difficulty is its division's: Bronze `easy`, Silver `medium`, Gold `medium-hard`, and Platinum, or a contest of a single division such as the US Open, `hard`. Its licence says it is for evaluation, with credit to USACO. Ids are `usaco-<cpid>`.

### Grading and exclusions

A problem scored by subtasks is passed only when every test passes, as an ICPC problem is. Interactive problems are excluded. A problem that accepts any of several answers is excluded with the reason that the source publishes no checker, until a teacher-written checker, kept only when it accepts every official answer, can judge it.

### What a source collects with

Every source's `collect` takes one `Fetching` (`web.py`): its own empty directory, the HTTP client, the pause between requests and the release day. `Site.download` streams a file to disk through the site's `robots.txt` check, `files.extract` unpacks a zip, and `contest_sites.published_tests` pairs a test data directory's inputs with their answers in natural order. The ICPC archive and git sources, COCI and USACO share them, and the contest sites share `span_contents` for the HTML element a statement sits in.

## Consequences

- `collect` reads COCI and USACO with their official tests, which `filter` checks like the ICPC packages'.
- Each USACO contest has to be added to the stage's config by hand once its results page is up.
- Problems that accept any of several answers are missing from these sources until the checker exists.
- A PDF statement is only as good as its layout reading: a table's header can come out as a paragraph above its rows, and an image left of the middle that is decorative is kept as a figure.
- COCI and USACO statements are for evaluation only.
