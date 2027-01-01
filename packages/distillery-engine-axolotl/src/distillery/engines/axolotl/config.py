"""Translates a ``train_sft`` stage's settings and context into an Axolotl config (ADR-0038).

Choices that are not settings are fixed here and covered by the program's
``implementation_version``:

- LoRA in bf16 with gradient checkpointing, on SDPA attention. Flash attention is not checked
  for Qwen3.5 in Axolotl, and sample packing needs the flash-linear-attention kernels, so
  examples are not packed.
- Checkpoints are saved into the stage's checkpoint directory, as ``checkpoint-<step>``, and
  none is ever deleted by Axolotl: the supervisor owns them once reported.
- No worker processes are forked to tokenize the dataset or to load batches. The stage process
  forks only after CUDA and the Hub's download threads have started, and the forked workers
  hung on Runpod. ``datasets`` forks a pool for any ``num_proc`` of 1 or more, so it is 0,
  which Axolotl passes through. The data and the batches are the same either way.
- No validation split and no experiment tracker: the supervisor reports the training metrics.
- The trainer plugin reports to the supervisor and obeys its commands.
"""

from pathlib import Path
from typing import Final

from distillery.core.api import DATASET_FILE, StageContext
from distillery.engines.axolotl.params import TrainSftParams

TRAINER_PLUGIN: Final = "distillery.engines.axolotl.trainer.DistilleryPlugin"
"""The Axolotl plugin, by class path, that connects the trainer to the stage protocol."""


def axolotl_config(
    params: TrainSftParams, context: StageContext, scratch_dir: Path
) -> dict[str, object]:
    """The Axolotl config that trains ``params`` in a stage run with ``context``. Axolotl keeps
    the prepared dataset in ``scratch_dir``."""
    return {
        "base_model": params.base_model,
        "revision_of_model": params.base_model_revision,
        "chat_template": params.chat_template,
        "datasets": [
            _source(params, context)
            | {
                "split": f"train[:{params.max_examples}]",
                "type": "chat_template",
                "field_messages": params.messages_field,
                "roles_to_train": ["assistant"],
            }
        ],
        "dataset_prepared_path": str(scratch_dir / "prepared"),
        "dataset_num_proc": 0,
        "val_set_size": 0.0,
        "sequence_len": params.sequence_len,
        "sample_packing": False,
        "adapter": "lora",
        "lora_r": params.lora_r,
        "lora_alpha": params.lora_alpha,
        "lora_dropout": params.lora_dropout,
        "lora_target_modules": list(params.lora_target_modules),
        "learning_rate": params.learning_rate,
        "lr_scheduler": "cosine",
        "warmup_ratio": params.warmup_ratio,
        "optimizer": "adamw_torch_fused",
        "num_epochs": params.num_epochs,
        "micro_batch_size": params.micro_batch_size,
        "dataloader_num_workers": 0,
        "gradient_accumulation_steps": params.gradient_accumulation_steps,
        "bf16": True,
        "tf32": True,
        "attn_implementation": "sdpa",
        "gradient_checkpointing": True,
        "gradient_checkpointing_kwargs": {"use_reentrant": False},
        "logging_steps": 1,
        "output_dir": str(context.checkpoint_dir),
        "save_strategy": "steps",
        "save_steps": params.save_steps,
        "save_total_limit": None,
        "resume_from_checkpoint": (
            None if context.resume_from is None else str(context.resume_from)
        ),
        "auto_resume_from_checkpoints": False,
        "plugins": [TRAINER_PLUGIN],
    }


def _source(params: TrainSftParams, context: StageContext) -> dict[str, object]:
    """Where the chats are read: the pinned file of the Hub dataset the params name, or else the
    chats file of the ``dataset`` stage the stage needs, as JSON lines."""
    if params.dataset is not None:
        return {
            "path": params.dataset,
            "revision": params.dataset_revision,
            "data_files": params.dataset_file,
        }
    given = context.only_input()
    if given is None:
        raise ValueError("a train_sft stage without a Hub dataset needs a dataset stage")
    return {"path": str(given / DATASET_FILE), "ds_type": "json"}
