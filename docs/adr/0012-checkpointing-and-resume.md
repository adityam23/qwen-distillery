# ADR-0012: Checkpointing and resume

- **Status:** Accepted; how a checkpoint is uploaded and kept, and the cadence of stages that checkpoint their work, amended by [ADR-0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)
- **Date:** 2026-12-02

## Context

Interruptible instances, budget stops and degradation exits are normal events. A topped-up run may resume on a different backend or GPU count, so checkpoints must not be tied to the sharding layout that wrote them.

## Decision

- **Format:** checkpoints are always saved in a **sharding-independent format**. For LoRA and adapters this is HF safetensors of the adapter plus optimizer and scheduler state. For full SFT this is PyTorch Distributed Checkpoint (DCP), which supports load-time resharding, for model and optimizer state. Each engine adapter declares its format, and the conformance suite tests a resume onto a different GPU count.
- **Cadence:** periodic checkpoints at an interval chosen by the planner so that the expected loss from a preemption stays under a configured share of stage cost; plus on every graceful exit.
- **Retention:** the store always keeps the **best** checkpoint (by intermediate eval score) and the **latest** checkpoint. Older ones are deleted after the next successful upload.
- **Upload:** the supervisor uploads checkpoints in the background, so the stage trains on while one uploads. A checkpoint reported while another uploads waits, and is skipped if a newer one is reported before its turn. Once the stage reports a checkpoint directory, the directory belongs to the supervisor: the stage must not change or delete it, and the supervisor deletes it from the node once a newer checkpoint is uploaded. When the stage process exits, the supervisor finishes the pending upload before it records the attempt's outcome, so the checkpoint of a graceful exit is always in the store.
- **Commit:** each checkpoint is uploaded under the attempt that made it, then recorded as the stage's latest in `state.json` by the same conditional write as every other state change, which succeeds only for the stage's live attempt. Only then is the checkpoint it replaced deleted. A node that outlived its attempt therefore cannot move the stage back to an older checkpoint or delete the one a new attempt continues from: its record fails, and it deletes only its own upload. Attempts never write to each other's files, and an attempt skips a checkpoint no newer than the latest, so it never writes over files a restore may be reading. The supervisor checks that its attempt is live before each upload too, so a superseded node does not upload a checkpoint only to delete it.
- **Export:** the exported artifact is always the **best** checkpoint (ADR-0017).
- **Trainer state:** step, data-loader position, RNG states and the WSD schedule phase are saved with every checkpoint, so resume continues the same data order.
- **RL rollouts:** saving the in-flight rollout batch is desirable. If an engine cannot do it cheaply, the current rollout batch is discarded on resume; this is acceptable.
- **Generation stages:** samples are persisted as they arrive (ADR-0013), so generation effectively checkpoints continuously.

## Consequences

- DCP checkpoints for full SFT of large students are big. Upload time feeds into the reserve computation (ADR-0011).
- Resume onto different hardware changes effective batch configuration; the adapter must preserve the global batch size by recomputing gradient accumulation.
