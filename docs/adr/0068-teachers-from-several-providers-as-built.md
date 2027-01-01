# ADR-0068: Teachers from several providers, as built

- **Status:** Accepted; what a spent daily cap does amended by [ADR-0069](0069-a-spent-teacher-quota-stops-the-stage.md)
- **Date:** 2026-12-31
- **Amends:** ADR-0064 (how free tiers are reached and how a stage names its teachers), ADR-0054 (one teacher plugin per `generate` stage) and ADR-0046 (the `openai_compatible` plugin needs an endpoint that reports costs).

## Context

ADR-0064 proposed free inference tiers (OpenRouter's `:free` models, NVIDIA NIM, Mistral's Experiment tier) as extra teachers, with each call sent to the teacher plugin that serves its model. The v1 training data needs a cheap or free teacher to summarise the reasoning of the solving teachers, so this is now built. Mistral has since withdrawn its free API: its free plan reaches the API only with pay-as-you-go billing turned on, so it is not one of the free tiers. Two things stood in the way. The `openai_compatible` plugin refused any endpoint that does not report the cost of a completion, and it sent OpenRouter's own `reasoning` and `provider` parameters with every request. The account the project uses on OpenRouter also enforces zero data retention, so OpenRouter's `:free` models, which keep prompts, need a key from an account without that policy.

## Decision

### Two dialects

The `openai_compatible` plugin's settings gain `api`:

- `openrouter`, the default, is unchanged: OpenRouter's `reasoning` and `provider` parameters, and a completion whose cost is not reported is refused.
- `openai` is the plain dialect of NVIDIA NIM and self-hosted servers. A request sends only the standard parameters, asks for the usage at the end of the stream with `stream_options`, and sends `reasoning_effort` only when its effort is not `none`. The reasoning is read from `reasoning` or `reasoning_content`, whichever the server streams. Usage is optional. Every completion costs nothing, and no cost is looked up, so the ledger books nothing for it. A paid endpoint other than OpenRouter is therefore not supported: its costs would go unbooked.

### Several teachers per stage

`TeacherParams` in `distillery.core.api` holds the teachers of any stage that asks teachers:

- `teachers` maps a name, such as `openrouter` or `nvidia`, to a plugin section and the models it serves. It is non-semantic: which provider serves a model does not change the stage key.
- `models` says how each model is asked (`TeacherModel`: `max_tokens` and reasoning effort, ADR-0067). Each model must be served by exactly one teacher.
- On a node, `node_teacher()` builds each plugin once, routes each request to the plugin that serves its model, and keeps completions in the store (`CachedTeacher`, ADR-0066).
- A stage reports each cost under `<teacher name> <model>`.

`generate` takes `TeacherParams` in place of its single `teacher` section. A run file with `teacher:` must move to `teachers:`.

### Daily caps

A daily cap answers with `429`, which the plugin retries like any rate limit and then gives up on as a failed call, not a `TeacherRejectedError`. The stage carries on with the other teachers, as ADR-0064 decided.

## Consequences

- Keys go in the keyring as `NVIDIA_API_KEY` and, for an OpenRouter account without zero data retention, `OPENROUTER_FREE_API_KEY`, and reach a node through `node.env` (ADR-0051).
- OpenRouter's `:free` models use the default `openrouter` dialect with the second account's key: OpenRouter reports their cost as zero, so nothing else changes for them.
- The live contract suite runs against each endpoint whose key the keyring holds, and skips the others. The plain dialect is checked only by the in-process stand-in until a key for such an endpoint is stored.
- A free tier that is down or capped fails its calls; whether a stage then waits for the cap to reset is decided by each stage that uses free teachers.
