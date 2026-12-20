# distillery-teacher-openai

Teacher client for any OpenAI-compatible endpoint that reports the cost of each completion, OpenRouter first (ADR-0013, ADR-0046, ADR-0067). Part of [qwen-distillery](../../README.md).

## Config

```yaml
kind: openai_compatible
api_key: secret://OPENROUTER_API_KEY    # resolved by the secret provider, never written here
base_url: https://openrouter.ai/api/v1  # optional
timeout_seconds: 600                    # optional; for a reply to start, then for each next part
attempts: 5                             # optional; sends of a request before giving up
backoff_seconds: 2                      # optional; range of the first wait before a retry
```

## Completions

Each request is streamed, so a completion may take as long as it needs while its parts keep arriving. It asks for the request's reasoning effort as `reasoning.effort`; the reasoning counts against `max_tokens`. It sends no token budget for reasoning, because OpenRouter turns one into an effort for every model that has no budget of its own, deepseek-v4-flash and inkling-2-mini among them. Every request sends `provider.require_parameters: true`, so OpenRouter routes it only to providers that support every parameter it sends instead of ones that would ignore some. The result keeps the answer and the reasoning apart, says whether `max_tokens` cut it short, and carries the provider that served it, the tokens spent reasoning and the cost OpenRouter reports in `usage.cost`. An endpoint that reports no cost is rejected, because its completions could not be booked in the run's ledger.

A request that gets no reply, an unreadable reply, a `408`, a `429`, a `5xx`, a completion that failed on the provider's side or one that stopped arriving midway is sent again after a random wait of up to `backoff_seconds × 2^n` seconds, capped at 60. What an attempt the provider started but did not finish cost is looked up at `/generation` once the request's last attempt ends, asked again after waits that double up to 60 seconds for up to 30 minutes while OpenRouter does not know it yet, since it records such a generation only minutes after it ends, and added to the request's cost, or to the `TeacherError` it raises; a request whose attempt's cost is not found by then fails. A `401` (bad key), `402` (no credit) or `404` (a model unknown, or excluded by the account's data policy such as zero data retention) raises `TeacherRejectedError` at once, since no request gets past it until the user acts. Any other error reply raises `TeacherError` for that request only.

## Conformance

`make test-integration` runs the `TeacherClient` contract suite against OpenRouter on `openai/gpt-oss-120b` with the key from the local `keyring` provider (`secret://OPENROUTER_API_KEY`), and is skipped without one. A run costs a fraction of a cent.
