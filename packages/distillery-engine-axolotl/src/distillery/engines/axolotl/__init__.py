"""Axolotl engine adapter: the ``train_sft`` stage, LoRA supervised fine-tuning (ADR-0038).

``program`` plans the stage and names its process, ``runtime``, which runs in the engine image
with Axolotl installed. Axolotl is not a dependency of this package: the image provides it.
"""
