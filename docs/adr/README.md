# Architecture Decision Records

This directory holds the architecture decisions for qwen-distillery. See [ADR-0001](0001-record-architecture-decisions.md) for the process and status meanings.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-product-scope.md) | Product scope | Accepted |
| [0003](0003-system-architecture-and-package-layout.md) | System architecture and package layout | Accepted (amended by [0035](0035-m1-as-delivered-and-roadmap.md) and [0044](0044-eval-stage-and-m2-scope.md)) |
| [0004](0004-run-and-stage-domain-model.md) | Run and stage domain model | Accepted (amended by [0035](0035-m1-as-delivered-and-roadmap.md), [0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md) and [0069](0069-a-spent-teacher-quota-stops-the-stage.md)) |
| [0005](0005-plugin-interfaces.md) | Plugin interfaces | Accepted (amended by [0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md), [0041](0041-synchronous-sandbox-interface.md), [0044](0044-eval-stage-and-m2-scope.md)) |
| [0006](0006-configuration-system.md) | Configuration system | Accepted (amended by [0033](0033-user-config-and-node-secrets-in-m1.md)) |
| [0007](0007-training-engines.md) | Training engines | Accepted (amended by [0030](0030-m1-spike-results.md) and [0038](0038-axolotl-train-sft-stage.md)) |
| [0008](0008-compute-backends.md) | Compute backends | Accepted (SkyPilot-for-Runpod superseded by [0027](0027-runpod-backend.md); amended by [0031](0031-runpod-on-demand-pods.md)) |
| [0009](0009-networking.md) | Networking | Accepted (amended by [0030](0030-m1-spike-results.md)) |
| [0010](0010-stage-supervisor-and-relay.md) | Stage supervisor and relay protocol | Accepted (amended by [0028](0028-run-watcher.md), [0032](0032-watcher-protocol-as-built.md), [0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md) and [0039](0039-a-failed-stage-says-why.md)) |
| [0011](0011-budget-calculator-and-cost-control.md) | Budget calculator and cost control | Accepted (amended by [0053](0053-teacher-costs-in-the-ledger.md)) |
| [0012](0012-checkpointing-and-resume.md) | Checkpointing and resume | Accepted (amended by [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md) and [0066](0066-no-wasted-spend.md)) |
| [0013](0013-teachers-and-generation.md) | Teachers and generation | Accepted (amended by [0054](0054-generate-stage.md)) |
| [0014](0014-data-pipeline-decontamination-and-licensing.md) | Data pipeline, decontamination and licensing | Accepted |
| [0015](0015-sandbox.md) | Sandbox | Accepted (amended by [0029](0029-local-sandbox-isolation-on-runpod.md), [0041](0041-synchronous-sandbox-interface.md)) |
| [0016](0016-coding-domain-pack.md) | Coding domain pack | Accepted (amended by [0040](0040-slice-1-student-and-data.md), [0042](0042-post-release-coding-eval-set.md)) |
| [0017](0017-evaluation.md) | Evaluation | Accepted (amended by [0042](0042-post-release-coding-eval-set.md), [0044](0044-eval-stage-and-m2-scope.md)) |
| [0018](0018-observability.md) | Observability | Accepted (amended by [0034](0034-tracking-and-notifications-in-m1.md)) |
| [0019](0019-secrets.md) | Secrets | Accepted (amended by [0033](0033-user-config-and-node-secrets-in-m1.md)) |
| [0020](0020-storage-infrastructure-and-model-weights.md) | Storage, infrastructure hosting and model weights | Accepted (MinIO choice superseded by [0026](0026-self-hosted-s3-store-rustfs.md); amended by [0030](0030-m1-spike-results.md)) |
| [0021](0021-notifications.md) | Notifications | Accepted (amended by [0034](0034-tracking-and-notifications-in-m1.md)) |
| [0022](0022-cli.md) | Command-line interface | Accepted (amended by [0035](0035-m1-as-delivered-and-roadmap.md)) |
| [0023](0023-engineering-standards.md) | Engineering standards | Accepted (amended by [0036](0036-no-code-comments.md) and [0050](0050-checks-run-on-github-and-gate-merges.md)) |
| [0024](0024-roadmap-and-deferred-work.md) | Roadmap and deferred work | Accepted (amended by [0028](0028-run-watcher.md), [0030](0030-m1-spike-results.md), [0035](0035-m1-as-delivered-and-roadmap.md) and [0044](0044-eval-stage-and-m2-scope.md)) |
| [0025](0025-python-version.md) | Python version | Accepted |
| [0026](0026-self-hosted-s3-store-rustfs.md) | Self-hosted S3 store: RustFS replaces MinIO | Accepted |
| [0027](0027-runpod-backend.md) | Runpod backend | Accepted (spot, bid, GraphQL and consent superseded by [0031](0031-runpod-on-demand-pods.md)) |
| [0028](0028-run-watcher.md) | Run watcher | Accepted (amended by [0032](0032-watcher-protocol-as-built.md)) |
| [0029](0029-local-sandbox-isolation-on-runpod.md) | Local sandbox isolation on Runpod | Accepted (amended by [0045](0045-local-sandbox-as-built.md)) |
| [0030](0030-m1-spike-results.md) | M1 spike results | Accepted |
| [0031](0031-runpod-on-demand-pods.md) | Runpod on-demand pods | Accepted (amended by [0043](0043-eval-set-builder-as-stages.md) and [0066](0066-no-wasted-spend.md)) |
| [0032](0032-watcher-protocol-as-built.md) | The watcher protocol as built in M1 | Accepted (amended by [0039](0039-a-failed-stage-says-why.md)) |
| [0033](0033-user-config-and-node-secrets-in-m1.md) | User config and node secrets in M1 | Accepted (amended by [0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md) and [0051](0051-stage-plugin-secrets-from-the-node-environment.md)) |
| [0034](0034-tracking-and-notifications-in-m1.md) | Tracking and notifications in M1 | Accepted |
| [0035](0035-m1-as-delivered-and-roadmap.md) | M1 as delivered, and what moves to M2 | Accepted (amended by [0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md)) |
| [0036](0036-no-code-comments.md) | No code comments | Accepted |
| [0037](0037-stage-programs-as-plugins-and-node-images-per-kind.md) | Stage programs as plugins, and a node image per stage kind | Accepted (amended by [0053](0053-teacher-costs-in-the-ledger.md) and [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)) |
| [0038](0038-axolotl-train-sft-stage.md) | The Axolotl `train_sft` stage | Accepted (amended by [0072](0072-train-sft-on-a-dataset-stage.md)) |
| [0039](0039-a-failed-stage-says-why.md) | A failed stage says why, and its processes end with it | Accepted |
| [0040](0040-slice-1-student-and-data.md) | The student and the data of M2 slice 1 | Accepted |
| [0041](0041-synchronous-sandbox-interface.md) | The sandbox interface is synchronous | Accepted |
| [0042](0042-post-release-coding-eval-set.md) | A post-release coding eval set | Accepted (amended by [0048](0048-intermediate-eval-subset.md), [0049](0049-coding-eval-set-builder-as-built.md), [0052](0052-codeforces-source.md), [0054](0054-generate-stage.md), [0055](0055-agree-stage.md), [0056](0056-atcoder-and-codechef-sources.md), [0057](0057-leetcode-source-and-function-call-problems.md), [0058](0058-coci-and-usaco-sources.md) and [0070](0070-training-problems-from-open-r1-codeforces.md)) |
| [0043](0043-eval-set-builder-as-stages.md) | The eval set is built by a pipeline of stages on a CPU pod | Accepted (amended by [0049](0049-coding-eval-set-builder-as-built.md), [0054](0054-generate-stage.md) and [0055](0055-agree-stage.md)) |
| [0044](0044-eval-stage-and-m2-scope.md) | The `eval` stage, and the rest of M2 | Accepted (amended by [0060](0060-eval-stage-as-built.md) and [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)) |
| [0045](0045-local-sandbox-as-built.md) | The local sandbox as built | Accepted |
| [0046](0046-teacher-client-as-built.md) | The teacher client as built | Accepted (amended by [0067](0067-teacher-calls-stream-and-say-who-served-them.md) and [0068](0068-teachers-from-several-providers-as-built.md)) |
| [0047](0047-one-run-claim.md) | One run at a time, enforced by a run claim | Accepted |
| [0048](0048-intermediate-eval-subset.md) | The intermediate-eval subset and what degradation compares | Accepted |
| [0049](0049-coding-eval-set-builder-as-built.md) | The coding eval set builder as built, for official-test sources | Accepted (amended by [0051](0051-stage-plugin-secrets-from-the-node-environment.md), [0052](0052-codeforces-source.md), [0057](0057-leetcode-source-and-function-call-problems.md), [0058](0058-coci-and-usaco-sources.md), [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md), [0062](0062-collect-checkpoints-each-problem.md) and [0065](0065-codeforces-routes.md)) |
| [0050](0050-checks-run-on-github-and-gate-merges.md) | The checks run on GitHub and gate every merge | Accepted |
| [0051](0051-stage-plugin-secrets-from-the-node-environment.md) | Stage processes get their plugins' secrets from the node environment | Accepted |
| [0052](0052-codeforces-source.md) | Codeforces as a source of the coding eval set | Accepted (amended by [0054](0054-generate-stage.md), [0056](0056-atcoder-and-codechef-sources.md) and [0065](0065-codeforces-routes.md)) |
| [0053](0053-teacher-costs-in-the-ledger.md) | Stages report teacher costs, and the supervisor books them in the ledger | Accepted (amended by [0066](0066-no-wasted-spend.md)) |
| [0054](0054-generate-stage.md) | Generated tests: the generate stage | Accepted (amended by [0055](0055-agree-stage.md), [0057](0057-leetcode-source-and-function-call-problems.md), [0059](0059-teacher-checkers-for-official-tests.md), [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md) and [0063](0063-generate-token-budget.md)) |
| [0055](0055-agree-stage.md) | Generated tests: the agree stage | Accepted (amended by [0057](0057-leetcode-source-and-function-call-problems.md), [0059](0059-teacher-checkers-for-official-tests.md) and [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)) |
| [0056](0056-atcoder-and-codechef-sources.md) | AtCoder and CodeChef as sources of the coding eval set | Accepted |
| [0057](0057-leetcode-source-and-function-call-problems.md) | LeetCode as a source, and problems whose solution is a class | Accepted |
| [0058](0058-coci-and-usaco-sources.md) | COCI and USACO as sources with official tests | Accepted (amended by [0059](0059-teacher-checkers-for-official-tests.md)) |
| [0059](0059-teacher-checkers-for-official-tests.md) | Teacher-written checkers for problems with official tests | Accepted |
| [0060](0060-eval-stage-as-built.md) | The `eval` stage as built | Accepted |
| [0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md) | One work loop, checkpoints stored by content, and plan-time checks of a stage's inputs | Accepted (amended by [0062](0062-collect-checkpoints-each-problem.md), [0066](0066-no-wasted-spend.md) and [0072](0072-train-sft-on-a-dataset-stage.md)) |
| [0062](0062-collect-checkpoints-each-problem.md) | `collect` checkpoints each problem it reads | Accepted |
| [0063](0063-generate-token-budget.md) | `generate` gives each completion room for a test kit | Accepted (amended by [0067](0067-teacher-calls-stream-and-say-who-served-them.md)) |
| [0064](0064-free-inference-tiers-as-teachers.md) | Free inference tiers as extra teachers | Accepted (amended by [0068](0068-teachers-from-several-providers-as-built.md)) |
| [0065](0065-codeforces-routes.md) | `collect` reaches Codeforces through a relay, and reads Luogu's copy as a last resort | Accepted |
| [0066](0066-no-wasted-spend.md) | Nodes stop resumably before their deadline, teacher completions are kept, and stages carry inputs they do not change | Accepted |
| [0067](0067-teacher-calls-stream-and-say-who-served-them.md) | Teacher calls stream, ask only providers that take every parameter, and say who served them | Accepted |
| [0068](0068-teachers-from-several-providers-as-built.md) | Teachers from several providers, as built | Accepted (amended by [0069](0069-a-spent-teacher-quota-stops-the-stage.md)) |
| [0069](0069-a-spent-teacher-quota-stops-the-stage.md) | A spent teacher quota stops the stage for the user to resume | Accepted |
| [0070](0070-training-problems-from-open-r1-codeforces.md) | Training problems from `open-r1/codeforces`, judged by its Python checkers | Accepted |
| [0071](0071-training-set-stages.md) | The training set is built by `solve`, `verify`, `summarise` and `dataset` | Accepted |
| [0072](0072-train-sft-on-a-dataset-stage.md) | `train_sft` trains on the chats of a `dataset` stage | Accepted |
