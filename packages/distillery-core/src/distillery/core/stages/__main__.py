"""``python -m distillery.core.stages KIND --context FILE`` runs a built-in stage program.

One entry point for every built-in kind, so running a stage never re-imports a module the
package has already loaded.
"""

import sys

from distillery.core.api.stage import StageKind
from distillery.core.stages.program import builtin_programs


def main(argv: list[str]) -> int:
    programs = builtin_programs()
    if not argv or argv[0] not in programs:
        known = ", ".join(sorted(programs))
        print(
            f"usage: python -m distillery.core.stages {{{known}}} --context FILE", file=sys.stderr
        )
        return 2
    return programs[StageKind(argv[0])].main(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
