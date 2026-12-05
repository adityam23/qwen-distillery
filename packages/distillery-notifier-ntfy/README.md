# distillery-notifier-ntfy

Sends run events to an [ntfy](https://ntfy.sh) topic. Part of [qwen-distillery](../../README.md).

## Config

```yaml
notifiers:
  - kind: ntfy
    url: https://ntfy.example.com   # the ntfy server
    topic: distillery
    timeout_seconds: 10             # optional
    events: all                     # optional; "all", or a list of event names
```

Without `events`, a notifier sends the default set: `run_succeeded`, `run_failed`, `run_stopped`, `stage_shortened`, `stage_stalled`, `stage_stopped:budget` and `stage_stopped:degraded`. Other names are `run_started` and `stage_<status>` for every stage status, such as `stage_running` or `stage_preempted`.

The watcher sends the events, so the ntfy server only has to be reachable from the machine that runs the watcher. Failures, stalls and budget stops are sent with high priority, and progress events such as `stage_running` with low priority. Each message is tagged with its event name.

An event the server does not accept, or that gets no reply, raises `NtfyError`. The watcher logs it and goes on with the other notifiers; the event is not sent again.
