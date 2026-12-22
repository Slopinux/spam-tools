"""Rebuild the original host tool with its embedded Rust source filename."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ORIGINAL = "553d478773965b2a926caaa2786c3699bcef82d5b9f09f3466146753aaca7c4d"


def compare(name, expected, actual):
    if expected != actual:
        raise SystemExit(f"{name} differs; check the pinned inputs and compiler versions")
    print(f"{name}: identical ({hashlib.sha256(actual).hexdigest()})", flush=True)


def main(kit, src):
    # Never execute anything from the supplied directory or read its configuration.
    for name in ("admin.py", "publisher.py", "spam"):
        compare(name, (kit / name).read_bytes(), (HERE / name).read_bytes())
    original = (kit / "spam-trust").read_bytes()
    if original == (HERE / "spam-trust").read_bytes():
        compare("spam-trust", original, (HERE / "spam-trust").read_bytes())
        return
    if hashlib.sha256(original).hexdigest() != ORIGINAL:
        raise SystemExit("spam-trust differs and is not the original distribution")
    labels = re.findall(rb"/home/[A-Za-z0-9._/-]+/trust\.rs", original)
    if len(labels) != 1:
        raise SystemExit("expected one source label")
    # Only the panic location label changes. Recompile from this checkout,
    # using the usual audit, and restore the portable build afterwards.
    cmd = ["make", "-C", str(src), "-f", "Makefile", "-f", str(HERE / "host.mk"),
           "-W", str(HERE / "trust.rs"), "admin-tools"]
    try:
        subprocess.run([*cmd, "TRUST_SOURCE_LABEL=" + labels[0].decode("ascii")], check=True)
        compare("spam-trust", original, (src / "build/bin/spam-trust").read_bytes())
    finally:
        subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
