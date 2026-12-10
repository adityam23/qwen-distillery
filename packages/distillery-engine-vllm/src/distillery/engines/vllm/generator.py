# pyright: basic, reportMissingImports=false, reportMissingModuleSource=false
"""vLLM, transformers and safetensors glue of the ``eval`` stage (ADR-0060).

Imports vLLM, so it only runs in the engine image. An adapter is merged into the base weights
on the CPU before vLLM takes the GPU, one shard of the base model at a time.
"""

import json
import math
import zlib
from collections.abc import Callable, Generator, Mapping, Sequence
from itertools import chain
from pathlib import Path
from typing import Any

import msgspec
import torch
from huggingface_hub import snapshot_download
from safetensors import safe_open
from safetensors.torch import load_file, save_file
from transformers import AutoTokenizer

from distillery.core.api import EvalProblem, require_release
from distillery.engines.vllm.params import EvalParams
from distillery.engines.vllm.program import VLLM_VERSION
from distillery.engines.vllm.runtime import Answered, Sample
from vllm import LLM
from vllm.inputs import tokens_input
from vllm.sampling_params import RequestOutputKind

ADAPTER_CONFIG = "adapter_config.json"
ADAPTER_WEIGHTS = "adapter_model.safetensors"
ADAPTER_PREFIX = "base_model.model."
LORA_A, LORA_B = ".lora_A.weight", ".lora_B.weight"
UNUSED_WEIGHTS = ["*.bin", "*.pt", "*.pth", "*.gguf"]


class VllmModel:
    """vLLM in this process, generating ``params.samples`` answers per problem, each problem
    with a seed of its own so that its answers do not depend on which others are generated with
    it. Sampling starts from any generation defaults the model ships, with the stage's settings
    on top."""

    def __init__(self, llm: LLM, params: EvalParams, prompts: Mapping[str, list[int]]) -> None:
        self._engine = llm.llm_engine
        self._params = params
        self._prompts = prompts
        self._defaults = llm.get_default_sampling_params()

    def answer(
        self, problems: Sequence[EvalProblem], stop: Callable[[], bool]
    ) -> Generator[Answered]:
        waiting: dict[str, EvalProblem] = {}
        try:
            for problem in problems:
                self._engine.add_request(
                    problem.id, tokens_input(self._prompts[problem.id]), self._sampling(problem)
                )
                waiting[problem.id] = problem
            while waiting and not stop():
                for output in self._engine.step():
                    if output.finished:
                        yield (
                            waiting.pop(output.request_id),
                            [
                                Sample(text=c.text, truncated=c.finish_reason == "length")
                                for c in output.outputs
                            ],
                        )
        finally:
            if waiting:
                self._engine.abort_request(list(waiting))

    def _sampling(self, problem: EvalProblem) -> Any:
        return msgspec.structs.replace(
            self._defaults,
            n=self._params.samples,
            temperature=self._params.temperature,
            top_p=self._params.top_p,
            top_k=self._params.top_k,
            max_tokens=self._params.max_tokens,
            seed=zlib.crc32(problem.id.encode()),
            output_kind=RequestOutputKind.FINAL_ONLY,
        )


def open_vllm(
    params: EvalParams, problems: Sequence[EvalProblem], adapter: Path | None, scratch: Path
) -> VllmModel:
    """vLLM on the base model, with ``adapter`` merged in when given, its context long enough
    for the longest prompt of ``problems`` and ``max_tokens`` after it."""
    require_release("vllm", VLLM_VERSION)
    prompts = _prompts(params, problems)
    model, revision = params.base_model, params.base_model_revision
    if adapter is not None:
        base = Path(snapshot_download(model, revision=revision, ignore_patterns=UNUSED_WEIGHTS))
        model, revision = str(merge_adapter(base, adapter, scratch / "merged")), None
    llm = LLM(
        model=model,
        revision=revision,
        max_model_len=max(map(len, prompts.values())) + params.max_tokens,
        language_model_only=True,
        seed=0,
    )
    return VllmModel(llm, params, prompts)


def _prompts(params: EvalParams, problems: Sequence[EvalProblem]) -> dict[str, list[int]]:
    """The tokens of each problem's prompt, by problem id, with the base model's chat template
    in the stage's thinking mode."""
    tokenizer = AutoTokenizer.from_pretrained(
        params.base_model, revision=params.base_model_revision
    )
    return {
        problem.id: tokenizer(
            tokenizer.apply_chat_template(
                [{"role": m.role.value, "content": m.content} for m in problem.messages],
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=params.thinking,
            ),
            add_special_tokens=False,
        ).input_ids
        for problem in problems
    }


def merge_adapter(base: Path, adapter: Path, destination: Path) -> Path:
    """The base model in ``base`` with the LoRA adapter in ``adapter`` merged in, in
    ``destination``. Each base shard that holds a module the adapter changes is rewritten there,
    one at a time; every other file is a link to the base's. Refuses an adapter that is not a
    plain LoRA on linear modules, or whose modules the base lacks, before writing anything."""
    config = json.loads((adapter / ADAPTER_CONFIG).read_text())
    _check_plain_lora(config)
    rank = config["r"]
    scale = config["lora_alpha"] / (math.sqrt(rank) if config.get("use_rslora") else rank)
    lora = load_file(adapter / ADAPTER_WEIGHTS)
    targets = _targets(lora)
    shards = {path: _keys(path) for path in base.glob("*.safetensors")}
    if missing := sorted(set(targets) - set().union(*shards.values())):
        raise RuntimeError(
            f"{len(missing)} of the adapter's {len(targets)} modules are not in the base model, "
            f"for example {missing[:3]}; it was trained on another model"
        )
    destination.mkdir(parents=True)
    for path in sorted(p for p in base.rglob("*") if p.is_file()):
        target = destination / path.relative_to(base)
        target.parent.mkdir(parents=True, exist_ok=True)
        if changed := shards.get(path, set()) & set(targets):
            _merge_shard(path, target, {key: targets[key] for key in changed}, lora, scale)
        else:
            target.symlink_to(path.resolve())
    return destination


def _check_plain_lora(config: Mapping[str, Any]) -> None:
    refused = {
        "use_dora": bool(config.get("use_dora")),
        "fan_in_fan_out": bool(config.get("fan_in_fan_out")),
        "bias": config.get("bias", "none") != "none",
        "modules_to_save": bool(config.get("modules_to_save")),
        "rank_pattern": bool(config.get("rank_pattern")),
        "alpha_pattern": bool(config.get("alpha_pattern")),
    }
    if found := [name for name, value in refused.items() if value]:
        raise RuntimeError(f"the adapter sets {', '.join(found)}; only a plain LoRA is merged")


def _targets(lora: Mapping[str, torch.Tensor]) -> dict[str, tuple[str, str]]:
    """The key of each base weight the adapter changes, with the keys of its LoRA A and B.
    Refuses an adapter with any other weight, or with an A or a B without the other."""
    targets: dict[str, tuple[str, str]] = {}
    for key in lora:
        if key.startswith(ADAPTER_PREFIX) and key.endswith(LORA_A):
            module = key.removeprefix(ADAPTER_PREFIX).removesuffix(LORA_A)
            targets[f"{module}.weight"] = (key, f"{ADAPTER_PREFIX}{module}{LORA_B}")
    if unpaired := sorted(set(lora).symmetric_difference(chain.from_iterable(targets.values()))):
        raise RuntimeError(f"the adapter holds weights that are not LoRA pairs: {unpaired[:3]}")
    return targets


def _keys(shard: Path) -> set[str]:
    with safe_open(str(shard), framework="pt") as file:
        return set(file.keys())


def _merge_shard(
    source: Path,
    target: Path,
    changed: Mapping[str, tuple[str, str]],
    lora: Mapping[str, torch.Tensor],
    scale: float,
) -> None:
    with safe_open(str(source), framework="pt") as file:
        metadata = file.metadata()
    tensors = load_file(source)
    for key, (a, b) in changed.items():
        weight = tensors[key]
        delta = lora[b].float() @ lora[a].float()
        tensors[key] = (weight.float() + scale * delta).to(weight.dtype)
    save_file(tensors, target, metadata=metadata)
