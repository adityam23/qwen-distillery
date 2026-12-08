# distillery-teacher-openai

Teacher client for any OpenAI-compatible endpoint that reports the cost of each completion, OpenRouter first (ADR-0013, ADR-0046). Part of [qwen-distillery](../../README.md).

## Config

```yaml
kind: openai_compatible
api_key: secret://OPENROUTER_API_KEY    # resolved by the secret provider, never written here
base_url: https://openrouter.ai/api/v1  # optional
timeout_seconds: 600                    # optional; per completion, reasoning included
attempts: 5                             # optional; sends of a request before giving up
backoff_seconds: 2                      # optional; range of the first wait before a retry
```

## Completions

Each request asks for capped reasoning (`reasoning.max_tokens`) within `max_tokens`. The result keeps the answer and the reasoning apart, says whether `max_tokens` cut it short, and carries the cost OpenRouter reports in `usage.cost`. An endpoint that reports no cost is rejected, because its completions could not be booked in the run's ledger.

A request that gets no reply, an unreadable reply, a `408`, a `429`, a `5xx` or a completion that failed on the provider's side is sent again after a random wait of up to `backoff_seconds × 2^n` seconds, capped at 60. A `401` (bad key), `402` (no credit) or `404` (a model unknown, or excluded by the account's data policy such as zero data retention) raises `TeacherRejectedError` at once, since no request gets past it until the user acts. Any other error reply raises `TeacherError` for that request only.

## Conformance

`make test-integration` runs the `TeacherClient` contract suite against OpenRouter on `openai/gpt-oss-120b` with the key from the local `keyring` provider (`secret://OPENROUTER_API_KEY`), and is skipped without one. A run costs a fraction of a cent.
