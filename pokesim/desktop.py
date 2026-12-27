"""The pokesim-desktop command: the Adventure Library on this computer, or a check of the bundled runtime."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys


def check(argv):
    """Run --check-runtime, for this command and for ``python -m pokesim``."""
    parser = argparse.ArgumentParser(description='Check the bundled PokeSim runtime')
    parser.add_argument('--check-runtime', action='store_true', help='Check dependencies with a demo ROM, then exit')
    parser.add_argument('--reference-archive', type=Path, help='Use the pinned reference ZIP instead of downloading it')
    args = parser.parse_args(argv)
    from .desktop_check import check_runtime
    check_runtime(args.reference_archive)


def main(argv=None):
    from . import platform_support
    platform_support.require_emulator()
    args = list(sys.argv[1:] if argv is None else argv)
    if '--check-runtime' in args:
        return check(args)
    from .__main__ import main as application_main
    if args and args[0] in {'--worker', 'worker', '--link-session'}:
        return application_main(args)
    return application_main(['--desktop', *args])


if __name__ == '__main__':
    main()
