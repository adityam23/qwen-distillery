"""vLLM engine adapter: the ``eval`` stage (ADR-0044, ADR-0060).

``program`` plans the stage and names its process, ``runtime``, which runs in the engine image.
Only ``generator`` imports vLLM, torch, transformers and safetensors, which the image provides;
they are not dependencies of this package.
"""
