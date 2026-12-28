"""Compare an extracted toolkit with what this checkout builds."""
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def main(kit):
    # Never execute anything from the supplied directory or read its configuration.
    for name in ("admin.py", "publisher.py", "spam", "spam-trust"):
        content = (kit / name).read_bytes()
        if content != (HERE / name).read_bytes():
            raise SystemExit(f"{name} differs; check the pinned inputs and compiler versions")
        print(f"{name}: identical ({hashlib.sha256(content).hexdigest()})", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
