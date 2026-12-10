# distillery-engine-vllm

vLLM engine adapter for [qwen-distillery](../../README.md). It provides the `eval` stage through the `distillery.stages` entry point: it merges the adapter of the `train_sft` stage it needs into the base model, or takes the base model alone for a baseline, generates answers to a domain's eval suite with vLLM, and scores them through the suite in a sandbox on the same node. The stage process runs in the `engine-vllm` image, which holds vLLM; this package does not depend on it. See ADR-0044 and ADR-0060.
