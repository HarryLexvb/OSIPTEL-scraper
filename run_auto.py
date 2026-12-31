"""Compatibility entry point: ``python run_auto.py FILE`` is ``python -m osiptel run FILE``."""

import sys

from osiptel.cli import main

if __name__ == "__main__":
    sys.exit(main(["run", *sys.argv[1:]]))
