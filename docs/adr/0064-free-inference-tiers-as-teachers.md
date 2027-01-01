# ADR-0064: Free inference tiers as extra teachers

- **Status:** Accepted; built as amended by [ADR-0068](0068-teachers-from-several-providers-as-built.md)
- **Date:** 2026-12-13
- **Amends:** ADR-0013 (which providers teachers come from) and ADR-0054 (one teacher plugin per `generate` stage).

## Context

ADR-0013 lets one OpenAI-compatible `TeacherClient` reach any provider, and names free inference tiers as an option. `generate` sends every completion to one teacher plugin with no failover (ADR-0054), and the pilot of 2026-12-12 used two paid OpenRouter models. `agree` keeps a generated test only when independent solutions agree on its output (ADR-0055), so more solvers from different model families make that agreement stronger. ADR-0059 already asks every solver for a checker.

Several providers serve capable reasoning models for free. Their limits, as third-party comparisons reported them in late 2026 and still to be confirmed in each provider's console:

- **OpenRouter `:free` models**, including NVIDIA Nemotron 3 Ultra and Nemotron 3.5, Google Gemma 4 and Meta Muse Ember: 20 requests a minute and 1,000 a day once the account has bought at least $10 of credit (50 a day before).
- **NVIDIA NIM** (build.nvidia.com), which serves Nemotron itself: about 40 requests a minute, with no published daily cap.
- **Mistral's Experiment tier**: about a billion tokens a month, for Mistral's own models.

Groq (200,000 tokens a day), SambaNova (20 requests a day) and Cerebras (now only a 30-day trial credit) allow too little for completions of up to 65,536 tokens (ADR-0063).

Free tiers may log prompts and train on them. The problems are public pages that any crawler has already read, and what teachers write for them is cheap to write again, so this exposes nothing the eval set depends on.

## Decision

When this is built:

- Free models join `generate` as extra **solvers**, which also write checkers. A test kit stays with the paid `kit_model` until free models are shown to write kits as well.
- A `generate` stage may name **several teacher plugins**, such as OpenRouter, NVIDIA NIM and Mistral, each with its own key and the models it serves, and each call goes to the plugin that serves its model.
- A provider's **daily cap** is a failure of the calls it refuses, not a `TeacherRejectedError`, so the stage carries on with the other teachers. A problem still needs at least two solutions (ADR-0054).
- Free models are **not used as judges** of coding answers, which the sandbox scores by running them against tests.

## Consequences

- Each free solver adds two completions per problem at no cost. A build of about 2,000 problems needs about 4,000 per solver, which takes about four days on OpenRouter's free tier alone, and spreads across providers.
- Free completions report no cost, so `budget_usd` bounds only the paid ones.
- The run file and the plan carry more than one teacher section, and the planner checks that each model has a teacher that serves it.
