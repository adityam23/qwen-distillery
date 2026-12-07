# ADR-0026: Self-hosted S3 store: RustFS replaces MinIO

- **Status:** Accepted
- **Date:** 2026-12-02
- **Supersedes:** the MinIO choice in ADR-0020 (artifact storage); the rest of ADR-0020 stands.

## Context

ADR-0020 named MinIO as the self-hosted S3-compatible store for testing, next to Cloudflare R2 as the default. Since then the official MinIO container images have been withdrawn from Docker Hub; only community rebuilds remain, and the most recent one we found was already four months old. We do not want a store whose distribution depends on a single unofficial rebuild.

Several maintained S3-compatible servers were considered:

| Server | Notes |
|---|---|
| Community MinIO rebuilds | Same server as before, but unofficial and lagging upstream |
| **RustFS** | Apache-2.0, MinIO-compatible API, small footprint, actively released |
| SeaweedFS | Mature and active, but a distributed system with more moving parts than a single test bucket needs |
| Garage | Lightweight and active; its conditional-write support was the least certain |

Run-state correctness depends on conditional writes (ADR-0010, ADR-0020), so the replacement had to pass the M1 conditional-write spike before being chosen as the default.

## Decision

- **RustFS is the default self-hosted S3-compatible store**, replacing MinIO wherever earlier ADRs mention it (ADR-0003, ADR-0005, ADR-0010, ADR-0020, ADR-0024). Cloudflare R2 remains the default store.
- The `s3` store plugin stays **server-agnostic**: it uses only the S3 API, with no RustFS-specific (or R2-specific) code paths. Any S3-compatible server may be configured.
- **A store may hold run state only if it passes the conditional-write conformance suite.** The M1 spike checks become an integration test suite shipped with the `s3` store plugin and runnable against any configured endpoint. It covers:
  - `If-None-Match: *` create-only puts;
  - `If-Match` compare-and-swap puts, including a missing key;
  - concurrent creates and concurrent compare-and-swap on one key, each with exactly one winner;
  - `If-None-Match` on multipart-upload completion;
  - `If-Match` on delete.
  - `If-None-Match: <etag>` on get, which answers 304 without the body while the object is unchanged. The run repository sends it on every read of `state.json`, so a heartbeat or a watcher pass that finds the state unchanged downloads nothing.
- v1 runs on RustFS. Cloudflare R2 stays in the design and is set up after v1; the suite runs against it then, as it does against any other store a user configures.
- The plugin maps **304 Not Modified** on a conditional get to `NotModifiedError`, and treats both **412 Precondition Failed** and **404 NoSuchKey** (returned by `If-Match` on a missing key, as AWS S3 also does) as a failed precondition.

## Spike result

RustFS 1.0.7 passed all 19 checks of the conformance suite: create-only and compare-and-swap puts, five rounds each of 16-way create and compare-and-swap races with exactly one winner, a conditional multipart completion and a conditional delete.

## Consequences

- Until R2 is added after v1, RustFS is the only proven run-state store.
- Swapping the self-hosted server again is a configuration change, not a code change, because the plugin is server-agnostic and the conformance suite decides eligibility.
- The package descriptions that mention MinIO are updated to say "S3-compatible (Cloudflare R2, RustFS, …)".
