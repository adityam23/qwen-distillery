# ADR-0021: Notifications

- **Status:** Accepted; who sends notifications and the default events amended by [ADR-0034](0034-tracking-and-notifications-in-m1.md)
- **Date:** 2026-12-02

## Context

Runs continue without the laptop, so the user needs to hear about important events elsewhere.

## Decision

- Notifications go through the `Notifier` interface.
- **ntfy** is the default implementation, self-hosted on the VPS, with phone push. **Webhooks** (Discord, Slack) are a second implementation.
- Each change of a run's state yields its `RunEvent`s, written to `runs/<run_id>/events/` (ADR-0004). The watcher relays the events not yet sent to the configured notifiers; nodes never notify.
- Events that notify by default: run succeeded, run failed, stage stopped by budget, stage stopped by degradation, stage stalled (relay could not provision), overrun policy shortened a stage. The user can configure which events notify. M1 defines only the events something emits; the budget, degradation and shortening events are added with the work that emits them.

## Consequences

- Notification delivery is best-effort; the event log in the ArtifactStore is the record.
