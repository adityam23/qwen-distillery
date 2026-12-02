# ADR-0021: Notifications

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Runs continue without the laptop, so the user needs to hear about important events elsewhere.

## Decision

- Notifications go through the `Notifier` interface.
- **ntfy** is the default implementation, self-hosted on the VPS, with phone push. **Webhooks** (Discord, Slack) are a second implementation.
- Supervisors and the runner emit `RunEvent`s to `runs/<run_id>/events/` and to the configured notifiers.
- Events that notify by default: run succeeded, run failed, stage stopped by budget, stage stopped by degradation, stage stalled (relay could not provision), overrun policy shortened a stage. The user can configure which events notify.

## Consequences

- Notification delivery is best-effort; the event log in the ArtifactStore is the record.
