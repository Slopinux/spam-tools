"""Online transfer helper. Keep root, targets and publisher keys on the signing machine."""
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def main(args):
    os.umask(0o077)
    cfg = json.loads((HERE / "access.json").read_text())
    if len(args) == 3 and args[0] == "get":
        _, channel, folder = args
        subprocess.run([sys.executable, "-IB", HERE / "admin.py", "snapshot", channel,
                        folder, cfg["pins"][channel], cfg["url"]], check=True)
        print("Verified", channel, "pin:", cfg["pins"][channel])
        return
    if args == ["check"]:
        data = b"{}"
    elif len(args) == 2 and args[0] == "send":
        with Path(args[1]).open("rb") as f:
            data = f.read(64 * 1024 * 1024 + 1)
        if not 0 < len(data) <= 64 * 1024 * 1024:
            raise SystemExit("Invalid request size")
    else:
        raise SystemExit("Usage: publisher.py get CHANNEL NEW_DIR | check | send SIGNED.json")
    identity = Path(os.environ.get("SPAM_SSH_IDENTITY", "~/.ssh/slopinux-publish")).expanduser()
    ssh = ["ssh", "-T", "-F", "/dev/null", "-oStrictHostKeyChecking=yes", "-oIdentitiesOnly=yes",
           "-oGlobalKnownHostsFile=/dev/null", "-oUserKnownHostsFile=" + str(HERE / "known_hosts"),
           "-oForwardAgent=no", "-oClearAllForwardings=yes", "-oConnectTimeout=12", "-i", identity,
           "-p", str(cfg["port"]), "-l", "spampub", cfg["host"], "submit"]
    result = subprocess.run(ssh, input=data, capture_output=True, timeout=220)
    if args == ["check"] and result.returncode == 1 and b"Release refused;" in result.stderr:
        print("SSH accepted the key. Receiver correctly rejected an empty request. No changes.")
        return
    if args[0] == "send" and result.returncode == 0 and result.stdout == (
            "OK " + json.loads(data)["channel"] + "\n").encode():
        print(result.stdout.decode().strip())
        return
    sys.stderr.buffer.write(result.stderr)
    raise SystemExit("No confirmation. Check repository state before retrying.")


if __name__ == "__main__":
    main(sys.argv[1:])
