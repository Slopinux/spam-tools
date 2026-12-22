"""Loopback-only smoke test of the forced SSH command with disposable keys."""
import getpass
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

import admin as a
from test_admin import spam


def test(d):
    host, client = d / "host", d / "client"
    for path in (host, client):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", path], check=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    username = getpass.getuser()
    (d / "known").write_text(f"[127.0.0.1]:{port} " + host.with_suffix(".pub").read_text())
    force = f"/usr/bin/python3 -IB {d}/admin.py receive"
    (d / "auth").write_text(f'restrict,command="{force}" ' + client.with_suffix(".pub").read_text())
    (d / "conf").write_text(
        f"ListenAddress 127.0.0.1\nPort {port}\nUsePAM no\nAllowUsers {username}\nHostKey {host}\nPidFile {d}/pid\n"
        f"AuthorizedKeysFile {d}/auth\nAuthenticationMethods publickey\nPasswordAuthentication no\n"
        f"PermitTTY no\nPermitUserRC no\nDisableForwarding yes\nForceCommand {force}\n")
    (d / "admin.py").write_text((a.HERE / "admin.py").read_text().replace("/etc/spam-admin/", f"{d}/"))
    for binary in ("spam", "spam-trust"):
        shutil.copyfile(a.HERE / binary, d / binary)
        (d / binary).chmod(0o700)
    repo = d / "live"
    keys, work = d / "online", d / "work"
    keys.mkdir()
    work.mkdir()
    opts = []
    for role in ["root", *a.ROLES]:
        path = (d if role in ("targets", "root") else keys) / role
        spam("key", "generate", path)
        opts.extend(["--role-key", f"{role}={path}.pub", *a.expiry(role, 400), "--signing-key", path])
    pin = spam("repo", "create", repo, "--name", "core", *opts)["root_sha256"]
    pub = d / "public"
    pub.mkdir()
    for role in ("root", "targets"):
        spam("key", "generate", d / f"other-{role}")
        file = pub / f"core-{role}.pub"
        shutil.copyfile(d / f"other-{role}.pub", file)
        shutil.copyfile(file, keys / f"{role}.pub")
        with (pub / "SHA256SUMS").open("a") as out:
            print(a.sha(file.read_bytes()), file.name, file=out)
    (d / "channels.json").write_text(json.dumps(
        {"core": dict(live=str(repo), work=str(work), keys=str(keys), pin=pin)}))
    subprocess.run([sys.executable, "-IB", d / "admin.py", "enrol", "core", repo, pin, d / "data",
                    d / "root", pub], check=True)
    cmd = ["ssh", "-o", "UserKnownHostsFile=" + str(d / "known"), "-o", "StrictHostKeyChecking=yes",
           "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-i", client, "-F", "/dev/null",
           "-p", str(port), "127.0.0.1"]
    server = subprocess.Popen([shutil.which("sshd"), "-D", "-e", "-f", d / "conf"],
                              stderr=subprocess.PIPE, text=True)
    try:
        first = server.stderr.readline()
        a.require("Server listening on 127.0.0.1" in first, first)
        for action in (["id"], [], ["submit"], ["submit"]):
            before = a.verify(repo, "core", pin)
            r = subprocess.run([*cmd, *action], input=(d / "data").read_bytes(), capture_output=True, timeout=15)
            if action == ["submit"] and before == 1:
                a.require(r.returncode == 0 and r.stdout.strip() == b"OK core", r.stderr)
                a.require(a.verify(repo, "core", pin) == 2, "wrong release")
            else:
                a.require(r.returncode == 1 and not r.stdout and b"Release refused" in r.stderr, r.stderr)
                a.require(a.verify(repo, "core", pin) == before, "changed on refusal")
        print("SSH: forced command, shell refusal, enrolment and replay checks OK")
    finally:
        server.terminate()
        log = server.communicate(timeout=5)[1]
        if sys.exc_info()[0]:
            print(log[-900:], file=sys.stderr)


if __name__ == "__main__":
    os.umask(0o077)
    a.require(os.getuid() != 0 and " " not in str(a.HERE), "requires ordinary user and path without spaces")
    with tempfile.TemporaryDirectory(dir=a.HERE) as tmp:
        test(Path(tmp))
