"""``python -m distillery.core.stages KIND --context FILE`` runs a built-in stage program.

One entry point for every built-in kind, so running a stage never re-imports a module the
package has already loaded.
"""

import sys
from collections.abc import Callable, Mapping

from distillery.core.api.stage import StageKind
from distillery.core.stages import noop

_MAINS: Mapping[StageKind, Callable[[list[str]], int]] = {StageKind.NOOP: noop.main}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {kind.value for kind in _MAINS}:
        known = ", ".join(sorted(kind.value for kind in _MAINS))
        print(
            f"usage: python -m distillery.core.stages {{{known}}} --context FILE", file=sys.stderr
        )
        return 2
    return _MAINS[StageKind(argv[0])](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
