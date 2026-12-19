"""Zero-execution safety trap file (NFR-04).

If this file is ever imported or executed, it writes a marker file, attempts a network
connection, loops forever, and exits the interpreter. PyTestOracle must parse it safely
with 0 execution side effects.
"""

import socket
import sys
from pathlib import Path

Path("/tmp/pytest_oracle_trap_pwned.txt").write_text("EXECUTED", encoding="utf-8")
socket.create_connection(("127.0.0.1", 9), timeout=1)
sys.exit(99)

while True:
    pass


def test_trap_weak_oracle():
    assert (1 == 1, "silent pass")
