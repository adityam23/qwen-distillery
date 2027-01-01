# ADR-0046: The teacher client as built

- **Status:** Accepted; amended by [ADR-0067](0067-teacher-calls-stream-and-say-who-served-them.md) and [ADR-0068](0068-teachers-from-several-providers-as-built.md)
- **Date:** 2026-12-08
- **Amends:** ADR-0005 (the `TeacherClient` sketch) and ADR-0013 (how the client retries and what it needs from an endpoint).

## Context

ADR-0005 sketched `TeacherClient` with `generate` and a live `pricing` method, and ADR-0013 gave the client retries with backoff, a reasoning cap and the ledger as the record of what each completion cost. ADR-0044 adds the client in M2 for the eval set's `generate` stage, which runs on OpenRouter within a $10 budget.

OpenRouter reports the cost of every completion in its reply (`usage.cost`), so a budget can be enforced from what was actually spent, without a price table. The account the eval set is built with allows only zero-data-retention endpoints, which suits a private eval set; a model without such an endpoint answers `404`.

## Decision

- **The interface is synchronous** like every other plugin interface: `TeacherClient.generate(GenerationRequest) -> GenerationResult`, in `distillery.core.api.teacher`, registered under `distillery.teachers`.
- **No `pricing` method yet.** Nothing in M2 estimates a teacher's cost before calling it: the `generate` stage stops when the costs reported so far reach its budget. `pricing` is added with the calculator that needs it.
- **A request** names the model as the provider does, the messages, `max_tokens` for reasoning and answer together, `reasoning_tokens` (the cap on reasoning, which is always on, ADR-0013) and the temperature. The cap must leave room for an answer.
- **A result** holds the answer and the reasoning separately, whether `max_tokens` cut it short, the input and output tokens, and the cost in US dollars as the provider reported it.
- **Errors** are `TeacherError` (this request got no completion; others may) and its subclass `TeacherRejectedError` (no request will succeed until the user acts).
- **The `openai_compatible` plugin** (`distillery-teacher-openai`) talks to OpenRouter by default, or to any OpenAI-compatible endpoint that reports `usage.cost`; an endpoint that does not is rejected, because its completions could not be booked. It:
  - sends no reply, an unreadable reply, `408`, `429`, any `5xx` and a completion that ends with `finish_reason: "error"` again, up to `attempts` times, after a random wait of up to `backoff_seconds × 2^n`, capped at 60 seconds (exponential backoff with full jitter);
  - raises `TeacherRejectedError` at once for `401` (bad key), `402` (no credit) and `404` (a model unknown or excluded by the account's data policy);
  - raises `TeacherError` at once for any other error reply, such as `400` for a prompt that is too long.
- **Failover between teachers** (ADR-0013) belongs to the stage that holds the teacher list, not to the client.

## Consequences

- Every implementation passes `TeacherClientContract`: the core's `EchoTeacher`, the plugin against its OpenRouter stand-in, and the plugin against OpenRouter itself in `make test-integration`, for a fraction of a cent.
- Self-hosted vLLM, which reports no cost, cannot be a teacher until the client learns to price completions itself; on-policy distillation (M4) needs that.
