"""``python -m stonks.autodeploy`` (the supervisor runs ``run``)."""

import sys

from stonks.autodeploy.cli import main

if __name__ == "__main__":
    sys.exit(main())
