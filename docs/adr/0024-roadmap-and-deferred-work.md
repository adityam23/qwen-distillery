# ADR-0024: Roadmap and deferred work

- **Status:** Accepted; milestones, spikes and deferred work amended by [ADR-0028](0028-run-watcher.md), [ADR-0030](0030-m1-spike-results.md), [ADR-0035](0035-m1-as-delivered-and-roadmap.md) and [ADR-0044](0044-eval-stage-and-m2-scope.md)
- **Date:** 2026-12-02

## Context

The full vision covers several distillation methods, RL, many domains, several backends and model surgery. Building it all at once would produce a wide but shallow scaffold. We build vertical slices instead.

## Decision

### Milestones

- **M1 — Core platform:** domain model, interfaces and fakes, config resolver, planner and calculator (dry run), runner, supervisor, relay, ledger, MLflow tracker, Infisical secrets, S3 store (R2 and MinIO), ntfy notifier, SkyPilot backend for Runpod, `infra up`, CLI.
- **M2 — Coding SFT end to end:** OpenRouter generation, mandatory decontamination, sandboxed filtering and ranking, Axolotl LoRA and full SFT, baseline/intermediate/final eval, degradation exit, budget cap and resume, export to HF. Starting with Qwen 3.6 9B.
- **M3 — RL:** verl GRPO-family training on coding with sandbox rewards.
- **M4 — On-policy distillation:** verl with a self-hosted Qwen-family teacher on a Runpod Serverless vLLM endpoint.
- **M5 — Free backends:** Modal and Kaggle adapters.
- **M6 — UI/UX domain**, then the **cybersecurity domain**, the **slime** adapter, and the **transform stage**.

**v1 = M1 + M2.**

### M1 verification spikes

These assumptions are checked at the start of M1, before building on them:

1. Conditional writes (`If-Match` / `If-None-Match`) on Cloudflare R2 and MinIO (ADR-0010, ADR-0020).
2. SkyPilot support for Runpod interruptible instances and live offer pricing (ADR-0008, ADR-0011).
3. User-namespace availability for nsjail or bubblewrap inside Runpod containers (ADR-0015).
4. Tailscale userspace networking inside Runpod containers (ADR-0009).
5. Whether Runpod Pods (or SkyPilot) can use a model cache (ADR-0020).
6. Axolotl and verl extension points for step-boundary control, `start_decay` and in-process eval (ADR-0007, ADR-0017).
7. Kaggle GPU-session internet access, needed for live metrics from Kaggle (ADR-0008; affects M5).

### Deferred designs, recorded so v1 does not block them

- **Model transform stage:** the `transform` stage kind is reserved. Planned variants: structured pruning followed by heal-distillation (Minitron-style), and abliteration-style removal of knowledge not useful for the target task (in the spirit of heretic/abliteration, but aimed at knowledge rather than refusals), to make room for useful knowledge.
- **Student output modes:** hybrid (thinking plus non-thinking) and non-thinking (compressed rationales) as recipe options, once they can be compared with the eval suite.
- **UI/UX domain:** React plus Tailwind output; rewards from the real rendered output, by recreating existing designs and checking faithfulness. Planned reward: Playwright rendering at several viewports, perceptual visual similarity, DOM and layout similarity, an axe-core accessibility score, a VLM rubric judge, and a secure-generation checker modelled on hyperlambda.dev's verification approach. Reference designs from open datasets plus teacher-generated designs. To be revisited at M6.
- **Cybersecurity domain:** CTF-style tasks plus Metasploit, in Firecracker-isolated targets on a KVM-capable host. Sandbox host and isolation decided when coding is done.
- **Long-running controller on the VPS:** watches runs and recovers stalled relays; reuses relay code and state files.
- **Concurrent runs** and a global monthly spending cap.
- **Hyperparameter sweeps** as a `sweep` stage type, only when the budget allows.
- **Unsloth adapter** for free-tier T4 GPUs.
- **Embedding-based decontamination** as an optional addition.
- **Students larger than 40B and other model families.**

## Consequences

- Anything not in M1 or M2 is designed for, not built. Reserved stage kinds and interfaces ensure later milestones add packages rather than refactor the core.
