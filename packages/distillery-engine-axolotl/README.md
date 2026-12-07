# distillery-engine-axolotl

Axolotl engine adapter for [qwen-distillery](../../README.md). It provides the `train_sft` stage, LoRA supervised fine-tuning of a Hugging Face model on a Hub chat dataset, through the `distillery.stages` entry point. The stage process runs in the engine image, which holds Axolotl; this package does not depend on Axolotl itself. See ADR-0038.
