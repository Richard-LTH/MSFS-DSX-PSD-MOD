"""一键离线自测：python selftest.py [-v]"""
import sys

from dsx_flight.__main__ import _setup_logging
from dsx_flight.selftest import main

if __name__ == "__main__":
    _setup_logging(False)
    sys.exit(main("-v" in sys.argv))
