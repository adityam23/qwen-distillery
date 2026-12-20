# ADR-0067: Teacher calls stream, ask only providers that take every parameter, and say who served them

- **Status:** Accepted
- **Date:** 2026-12-19
- **Amends:** ADR-0046 (the request, the result and the errors of `TeacherClient`, and how the `openai_compatible` plugin calls OpenRouter) and ADR-0063 (how `generate` sets reasoning).

## Context

In the pilot retry of 2026-12-16, `deepseek/deepseek-v4-flash` and `thinkingmachines/inkling-2-mini` wrote the whole 131,072 tokens `max_tokens` allowed for five problems. A diagnostic call on 2026-12-19 had inkling answer one of those prompts in 26,895 tokens, 18,463 of them reasoning, on the provider OpenRouter chose; the same call to deepseek had not finished after an hour. Nothing recorded which provider served a completion or how much of it was reasoning, so the runs could not say why.

Streamed diagnostic calls on 2026-12-20, with this ADR's request body, `max_tokens` 131,072 and a 32,768-token reasoning budget, kept every part on disk and showed:

- With `provider.require_parameters`, inkling-2-mini was served by Inworld and answered both prompts it had been cut short on: AtCoder ABC461 C in 20,693 tokens (16,733 reasoning) and CodeChef START238 STSMDM in 53,412 (35,373 reasoning).
- deepseek-v4-flash was served by Cohere, which caps a completion at 131,072 tokens, and did not keep to the budget: it reasoned 65,134 tokens on ABC461 C before answering, and all 131,072 on STSMDM without starting an answer, over 24 minutes. Its reasoning read as steady work on the problem, not repetition. Every deepseek completion cut short in the 2026-12-16 retry cost exactly 131,072 tokens at Cohere's price.
- OpenRouter answered `404` for the generation of a stream cut off midway for 12 to 24 minutes after it ended.

OpenRouter's documentation says:

- A reasoning token budget (`reasoning.max_tokens`) is passed on only to models that keep to one, such as Gemini, Anthropic and some Qwen models. For others it becomes an effort, and an effort reserves a share of `max_tokens` for reasoning, about 80% at `high`, so a larger `max_tokens` lets reasoning run longer. Each model accepts some efforts: deepseek-v4-flash `xhigh`, `high` and `none`; inkling-2-mini `max`, `high`, `medium`, `low`, `minimal` and `none`.
- A provider that does not support a parameter ignores it, unless the request sets `provider.require_parameters`, which excludes such providers.
- A request that is not streamed runs to its end and is billed in full even when the client stops waiting. The client's 600-second timeout therefore paid for completions it never received and asked for them again.
- A streamed completion names its generation in every part and its provider and usage at the end, and `GET /generation?id=` reports a generation's cost.

## Decision

- **A request** carries `reasoning`: either a token budget, fewer than `max_tokens`, or a `ReasoningEffort` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`). `reasoning_tokens` is gone. `generate`'s `reasoning` param defaults to the 32,768-token budget it had.
- **A result** also carries `reasoning_tokens`, the part of `output_tokens` spent reasoning, and `provider`, who served it (empty when the endpoint does not say). Its `cost` is what the request cost, including attempts that failed after the provider started them.
- **`TeacherError` carries `cost`**, what the request cost although it failed. `generate` books it, for a rejected request too, and names the provider and the reasoning tokens when a completion is cut short.
- **The `openai_compatible` plugin**:
  - streams every completion, with `timeout_seconds` as the wait for the reply to start and then for each next part, so a long completion is never cut off by a total timeout;
  - sends the budget as `reasoning.max_tokens` and an effort as `reasoning.effort`, and every request with `provider.require_parameters: true`; it pins no provider;
  - also retries a completion that stops arriving midway;
  - adds to the request's cost what each failed attempt cost: the usage it reported, nothing if no generation was started, or else the generation's cost from `/generation`. OpenRouter records a generation cut off midway only minutes after it ends (12 to 24 minutes for those seen on 2026-12-20), so the client retries the completion at once and looks those costs up after the request's last attempt, asking again after waits that double up to 60 seconds while OpenRouter answers `404` or fails in a way a retry may get past, for up to 30 minutes. A request whose attempt's cost is not found by then fails with what it is known to have spent, so no spend goes unbooked without an error saying so.

## Consequences

- A kept completion of ADR-0066 holds its provider and reasoning tokens, and its reasoning even when it was cut short, so the next truncation can be explained from the store.
- Requests and results change shape: completions kept before this change are not found again, and `generate` has a new stage key.
- A model with no provider that supports every parameter sent is refused by OpenRouter with `404`, which raises `TeacherRejectedError` at once.
- An OpenAI-compatible endpoint other than OpenRouter must stream in OpenRouter's shape and answer `/generation` for the cost of a failed attempt; otherwise such a request fails instead of retrying.
