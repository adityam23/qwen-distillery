# ADR-0063: `generate` gives each completion room for a test kit

- **Status:** Accepted
- **Date:** 2026-12-13
- **Amends:** ADR-0054 (the limits of each completion).

## Context

`generate` asked each completion for at most 16,384 tokens, with 8,192 of them for reasoning. In the pilot run of 2026-12-12, `deepseek/deepseek-v4-flash` wrote 50 test kits, and `max_tokens` cut 46 of them short, so every problem without official tests but one was excluded before `agree`. A kit holds a generator, an input validator and sometimes a checker, so its answer is long, and DeepSeek through OpenRouter does not keep to `reasoning_tokens`: asked to reason in at most 1,000 tokens, it reasoned in about 2,600. The completions are cheap: the pilot's 54 cost $0.09 together, and at $0.18 per million output tokens a 65,536-token completion costs about $0.012.

## Decision

- `max_tokens` defaults to 65,536, the most `thinkingmachines/inkling-2-mini`, the pilot's other teacher, may write, and `reasoning_tokens` to 32,768.
- A completion cut short is still a failure (ADR-0054).

## Consequences

- A run that keeps the defaults has a new stage key for `generate`, so it asks the teachers again; `collect` is reused.
- Kits and solutions may cost up to four times as much each. `budget_usd` still bounds the stage's spend.
- A teacher whose provider allows fewer than 65,536 output tokens needs `max_tokens` set lower in the run file.
