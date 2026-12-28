"""SPAM offline client and restricted receiver. No remote paths or executable names."""
import argparse
import base64
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
CHANNELS = ("core", "extra", "community", "dev")
HEX = re.compile(r"[a-f0-9]{64}")
MAX = 64 * 1024 * 1024
ROLES = ["targets", "snapshot", "timestamp"]
# How release.py of Slopinux/slopinux marks a release that is only for tests (D-265): a file
# beside the package and the recipe, and a comment line in package.toml, which starts like this.
TEST_ONLY = "TEST-ONLY"
TEST_ONLY_LINE = "# Only for tests"
# How many days the snapshot and the timestamp are valid that the receiver signs.
ONLINE_DAYS = (30, 7)
# The same on an installation medium: one month (D-284 of Slopinux/slopinux).
MEDIUM_DAYS = (31, 31)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def signed(path):
    return json.loads(json.loads(path.read_bytes())["signed"])


def refuse_marked(manifest, place, found=None):
    """Refuse a package whose package.toml, or what was found beside it, says it is only for tests."""
    if any(line.strip().startswith(TEST_ONLY_LINE) for line in manifest.splitlines()):
        found = found or f"{place} has the line '{TEST_ONLY_LINE}...'"
    name = re.search(r'^\s*name\s*=\s*"([\w.+-]+)"', manifest, re.M)
    require(not found, f"{name[1] if name else 'this package'} is only for tests, "
                       f"so no channel may have it: {found}")


def refuse_marked_archive(data, place):
    """The same for a signed archive: SPAM signs package.toml unchanged into both formats."""
    try:
        if data.startswith(b"SLPKG\0\r\n"):
            size = int.from_bytes(data[16:24], "little")
            manifest = json.loads(data[32:32 + size], object_pairs_hook=unique)["package"]
        else:
            require(data.startswith(b"SLREC\x01\r\n"), "unknown format")
            size = int.from_bytes(data[8:12], "little")
            manifest = data[12:12 + size].decode()
        require(isinstance(manifest, str), "not a text")
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"{place}: cannot read its package.toml: {exc}") from exc
    refuse_marked(manifest, f"package.toml in {place}")


def package(args):
    """Sign the package and the recipe of a directory that release.py prepared."""
    release, sums = args.release, args.release / "SHA256SUMS"
    require(sums.is_file(), f"{sums}: missing, so this is not a prepared release")
    listed = sums.read_text()
    parts = [release / "tree"]
    if "  recipe/" in listed or os.path.lexists(release / "recipe"):
        parts.append(release / "recipe")
    mark, found = release / TEST_ONLY, None
    if os.path.lexists(mark):  # whatever it is, listed or not
        found = f"there is {mark}"
    elif any(line.partition("  ")[2] == TEST_ONLY for line in listed.splitlines()):
        found = f"{sums} names {TEST_ONLY}, which is missing"
    for part in parts:
        refuse_marked((part / "package.toml").read_text(), part / "package.toml", found)
    for part in parts:
        subprocess.run([HERE / "spam", "package", part, *(["--recipe"] if part.name == "recipe" else []),
                        "--sign-key", args.key, "--output", args.output], check=True, timeout=90)


def verify(repo, channel, pin):
    require(channel in CHANNELS and HEX.fullmatch(pin), "invalid repository")
    require(sha((repo / "metadata/root/1.json").read_bytes()) == pin, "anchor mismatch")
    n = int(subprocess.check_output([HERE / "spam-trust", "verify", channel, repo, pin], timeout=30))
    require(not (repo / f"metadata/root/{n+1}.json").exists(), "unexpected root")
    return n


def snapshot(url, channel, pin, dest):
    """Fetch only the public metadata needed by the offline publisher."""
    require(url.startswith("https://"), "HTTPS required")
    dest.mkdir(mode=0o700)

    def fetch(rel, missing=False):
        try:
            req = urllib.request.Request(f"{url.rstrip('/')}/{channel}/{rel}",
                                         headers={"User-Agent": "Slopinux-SPAM-admin/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                require(r.geturl().startswith("https://"), "insecure redirect")
                data = r.read(8 * 1024 * 1024 + 1)
        except urllib.error.HTTPError as e:
            if missing and e.code == 404:
                return None
            raise
        require(len(data) <= (65536 if rel.startswith("metadata/root/") else 8 * 1024 * 1024),
                "metadata too large")
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return signed(path)

    for i in range(1, 65):
        if fetch(f"metadata/root/{i}.json", i > 1) is None:
            break
    else:
        raise ValueError("too many roots")
    info = fetch("repository.json")
    for role in ("snapshot", "targets"):
        v = info[role]["version"]
        require(type(v) is int and v > 0, "metadata version")
        info = fetch(f"metadata/{role}/{v}.json")
    verify(dest, channel, pin)


def expiry(role, days):
    date = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)
    return ["--expires", f"{role}={date:%Y-%m-%dT%H:%M:%SZ}"]


def encode(files):
    return {name: base64.b64encode(blob).decode("ascii") for name, blob in files.items()}


def request(args):
    repo, ch, pin = args.repo.resolve(), args.channel, args.pin
    n = verify(repo, ch, pin)
    require(not (repo / "pending").exists(), "repository has pending work")
    body = {"channel": ch, "root": n, "base": sha((repo / "repository.json").read_bytes())}
    if args.action == "enrol":
        pub = args.public.resolve()
        names = [f"{ch}-{r}.pub" for r in ("root", "targets")]
        checks = dict(line.split()[::-1] for line in (pub / "SHA256SUMS").read_text().splitlines())
        for name in names:
            require(checks[name] == sha((pub / name).read_bytes()), "unconfirmed key")
        envelope = subprocess.check_output(
            [HERE / "spam-trust", "enrol", ch, repo, pin, args.key.absolute(), *(pub / name for name in names)],
            timeout=30)
        body["files"] = encode({"root.json": envelope})
    elif args.action == "root":
        # A subsequent root-only rotation signed offline with SPAM.
        body["files"] = encode({"root.json": args.envelope.read_bytes()})
    else:
        with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
            copy = Path(tmp) / "copy"
            shutil.copytree(repo, copy)
            rotate = args.action == "rotate-targets"
            cmd = [HERE / "spam", "repo", "rotate-key" if rotate else args.action, copy]
            archives = {}
            if rotate:
                cmd.extend(["--role", "targets", "--old", args.old.absolute(), "--new", args.new.absolute(),
                            "--signing-key", args.root_key.absolute(), *expiry("root", 730)])
            elif args.action == "publish":
                for path in args.archives:
                    require(path.suffix in (".slpkg", ".slrecipe"), "file type")
                    data = path.read_bytes()
                    refuse_marked_archive(data, path)
                    name = sha(data) + path.suffix
                    archives[name] = data
                    (Path(tmp) / name).write_bytes(data)
                    cmd.append(Path(tmp) / name)
                cmd.extend(["--publisher-key", args.publisher.absolute()])
            elif args.action == "unpublish":
                require(re.fullmatch(r"[a-z0-9][a-z0-9+._-]*@[A-Za-z0-9+._-]+", args.package),
                        "specify a single name@version")
                cmd.extend([args.package, "--reason", args.reason])
            cmd.extend(["--root-sha256", pin, "--signing-key", args.key.absolute(), *expiry("targets", 365)])
            result = subprocess.run([*cmd, "--json"], capture_output=True, timeout=90)
            pending = copy / "pending"
            if result.returncode != 1 or not (pending / "targets.json").is_file():
                raise ValueError("SPAM did not prepare a pending targets release: " +
                                 (result.stderr or result.stdout).decode(errors="replace")[:400])
            roles = ["root", *ROLES] if rotate else ROLES
            require(json.loads((pending / "plan.json").read_text())["roles"] == roles, "unexpected plan")
            if rotate:
                archives["root.json"] = (pending / "root.json").read_bytes()
            body["files"] = encode({"targets.json": (pending / "targets.json").read_bytes(), **archives})
    return json.dumps(body, separators=(",", ":")).encode()


def targets(repo):
    snap = signed(repo / "repository.json")["snapshot"]["version"]
    ver = signed(repo / f"metadata/snapshot/{snap}.json")["targets"]["version"]
    return signed(repo / f"metadata/targets/{ver}.json")


def metadata(repo):
    return targets(repo)["packages"]


def unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate field")
    return value


def decode(data):
    require(0 < len(data) <= MAX, "invalid request size")
    body = json.loads(data, object_pairs_hook=unique)
    require(set(body) == {"channel", "base", "root", "files"} and body["channel"] in CHANNELS,
            "unknown request")
    require(type(body["root"]) is int and HEX.fullmatch(body["base"]), "invalid base")
    items = body["files"]
    require(isinstance(items, dict) and 1 <= len(items) <= 65, "file count")
    require(set(items) in ({"root.json"}, {"root.json", "targets.json"}) or
            ("targets.json" in items and "root.json" not in items),
            "invalid release")
    for name in items:
        require(name in ("root.json", "targets.json") or re.fullmatch(r"[a-f0-9]{64}\.sl(pkg|recipe)", name),
                "unknown input")
        items[name] = base64.b64decode(items[name], validate=True)
        if name.endswith(".json"):
            require(len(items[name]) <= 8 * 1024 * 1024, "metadata too large")
        else:
            require(name.split(".")[0] == sha(items[name]), "archive hash mismatch")
            refuse_marked_archive(items[name], name)
    return body


def sign_online(repo, pin, keys, days=ONLINE_DAYS):
    cmd = [HERE / "spam", "repo", "sign", repo, "--root-sha256", pin]
    for role, days in zip(("snapshot", "timestamp"), days):
        cmd.extend(["--signing-key", keys / role, *expiry(role, days)])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, timeout=90)
    require(not (repo / "pending").exists(), "incomplete signatures")


def stage(repo, request, pin, keys):
    ch = request["channel"]
    n = verify(repo, ch, pin)
    require(n == request["root"] and request["base"] == sha((repo / "repository.json").read_bytes()),
            "stale release")
    items = request["files"]
    require(not (repo / "pending").exists(), "pending release")
    if set(items) == {"root.json"}:
        old = signed(repo / f"metadata/root/{n}.json")["roles"]
        new = repo / f"metadata/root/{n+1}.json"
        new.write_bytes(items["root.json"])
        require(verify(repo, ch, pin) == n + 1, "invalid root transition")
        roles = signed(new)["roles"]
        require(all(roles[k] == old[k] for k in ("timestamp", "snapshot")), "online keys are pinned")
        for role in ("root", "targets"):
            require(roles[role]["threshold"] == 1 and len(roles[role]["keys"]) == 2, "expected 1 of 2")
            if n == 1:
                require(set(old[role]["keys"]) < set(roles[role]["keys"]), "lost existing key")
                expected = (keys / f"{role}.pub").read_text().strip()
                require(set(roles[role]["keys"]) - set(old[role]["keys"]) == {expected}, "wrong enrolment")
        all_keys = [key for group in roles.values() for key in group["keys"]]
        require(len(set(all_keys)) == len(all_keys), "key reuse")
        return
    require(n >= 2, "onboarding required")
    prior = metadata(repo)
    pending = repo / "pending"
    pending.mkdir(mode=0o700)
    rotate = "root.json" in items
    roles = ["root", *ROLES] if rotate else ROLES
    plan = {"format": 1, "repository": ch, "base": request["base"], "root": n, "roles": roles}
    (pending / "plan.json").write_text(json.dumps(plan))
    shutil.copyfile(repo / "repository.json", pending / "base.json")
    for name, blob in items.items():
        if name in ("root.json", "targets.json"):
            (pending / name).write_bytes(blob)
            continue
        folder = repo / ("packages" if name.endswith(".slpkg") else "recipes")
        folder.mkdir(exist_ok=True)
        file = folder / name
        if file.exists():
            require(file.read_bytes() == blob, "changed existing archive")
        else:
            file.write_bytes(blob)
    # SPAM checks the pending plan, offline signature, added archives, recipes,
    # withdrawals and previous release before using either online key.
    sign_online(repo, pin, keys)
    require(verify(repo, ch, pin) == n + int(rotate), "unexpected root")
    additions = [p for p in metadata(repo) if p not in prior]
    require({p["url"].split("/")[-1] for p in additions} == set(items) - {"targets.json", "root.json"},
            "unreferenced or missing archive")


def medium_place(config, file):
    """Refuse a file inside a directory of any channel: a live tree is public and may have no other
    files, or the next renewal fails. The directory must exist."""
    # Nothing or a final slash: found here, not after the channel was renewed.
    require(str(file) and not str(file).endswith("/"), "the medium needs the name of a new file")
    parent = Path(file).parent.resolve(strict=True)
    for entry in config.values():
        for d in (Path(entry[k]).resolve() for k in ("live", "work", "keys")):
            require(d != parent and d not in parent.parents, f"the medium's file would be in {d}, a directory of a channel")
    require(not os.path.lexists(file), "the medium's file exists already")


def medium_dates(repo, root):
    """SPAM needs all four roles to be valid. The receiver signs two of them for the medium; the
    other two have the dates that a maintainer gave them."""
    until = signed(repo / "repository.json")["expires"]
    for role, document in (("root", signed(repo / f"metadata/root/{root}.json")), ("targets", targets(repo))):
        dates = [f"{dt.datetime.fromtimestamp(t, dt.timezone.utc):%Y-%m-%d %H:%M:%S} UTC" for t in (document["expires"], until)]
        require(document["expires"] >= until, f"the channel's {role} expires on {dates[0]}, but the medium must be valid "
                f"until {dates[1]}: a maintainer must sign {role} again first")


def write_medium(repo, file):
    """The metadata of a channel for an installation medium, without its packages: every root and
    what repository.json leads to."""
    snap = signed(repo / "repository.json")["snapshot"]["version"]
    targets = signed(repo / f"metadata/snapshot/{snap}.json")["targets"]["version"]
    names = ["repository.json", f"metadata/snapshot/{snap}.json", f"metadata/targets/{targets}.json",
             *(path.relative_to(repo).as_posix() for path in (repo / "metadata/root").iterdir())]
    with tarfile.open(file, "x", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(names):
            info = tarfile.TarInfo(name)
            info.size = (repo / name).stat().st_size
            with (repo / name).open("rb") as content:
                tar.addfile(info, content)
    sync_path(file)


def exchange(staged, live):
    """Atomically exchange two complete trees on Linux. No copy fallback."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(staged), -100, os.fsencode(live), 2) != 0:
        raise OSError(ctypes.get_errno(), "atomic directory exchange failed")


def sync_path(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def public_tree(live):
    """Never re-publish an unexpected file or follow a local link."""
    for path in live.rglob("*"):
        rel = path.relative_to(live).as_posix()
        require(not path.is_symlink(), "symlink in repository")
        if path.is_dir():
            require(rel in ("metadata", "metadata/root", "metadata/targets", "metadata/snapshot",
                            "packages", "recipes"), "unexpected directory")
        else:
            require(path.is_file() and path.stat().st_nlink == 1, "not a regular public file")
            require(rel == "repository.json" or re.fullmatch(
                r"metadata/(root|targets|snapshot)/[1-9][0-9]*\.json|packages/[a-f0-9]{64}\.slpkg|recipes/[a-f0-9]{64}\.slrecipe",
                rel), "unexpected file in public tree")


def receive(config, data, *, renew=None, medium=None):
    job = decode(data) if renew is None else None
    channel = job["channel"] if job else renew
    require(channel in CHANNELS, "channel")
    entry = config[channel]
    pin = entry["pin"]
    live, work, keys = (Path(entry[k]) for k in ("live", "work", "keys"))
    paths = (live, work, keys)
    for d in paths:
        require(d.is_dir() and d.is_absolute() and d.resolve() == d and d != Path("/"), "unsafe path")
        require(all(d not in other.parents for other in paths), "nested directory")
    require(len(set(paths)) == 3 and live.stat().st_dev == work.stat().st_dev, "separate paths on one volume required")
    require(not (work.stat().st_mode & 0o077), "private work directory required")
    with (work / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        public_tree(live)
        version = verify(live, channel, pin)
        if renew is not None:
            require(version >= 2, "onboarding required")
        if medium is not None:
            medium_place(config, medium)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            candidate = Path(tmp) / "new"
            shutil.copytree(live, candidate)
            if medium is not None:
                sign_online(candidate, pin, keys, MEDIUM_DAYS)
                require(verify(candidate, channel, pin) == version, "unexpected root")
                medium_dates(candidate, version)
                write_medium(candidate, Path(tmp) / "medium")
            if renew is not None:
                # After a medium this signs higher versions, so the channel is always newer than it.
                sign_online(candidate, pin, keys)
                require(verify(candidate, channel, pin) == version, "unexpected root")
            else:
                stage(candidate, job, pin, keys)
            public_tree(candidate)
            for path in reversed([candidate, *candidate.rglob("*")]):
                path.chmod(0o755 if path.is_dir() else 0o644)
                sync_path(path)
            # The prior tree is retained privately until the next successful update.
            backup = work / f"{channel}.previous"
            if backup.exists():
                shutil.rmtree(backup)
            exchange(candidate, live)
            candidate.rename(backup)
            for parent in (live.parent, work):
                sync_path(parent)
            # Only now: without the newer versions in the channel, the next renewal would sign the
            # medium's again with other contents, and a client that knows them would refuse that.
            if medium is not None:
                with open(medium, "xb") as file:
                    file.write((Path(tmp) / "medium").read_bytes())
                sync_path(medium)
        return channel


def main():
    os.umask(0o077)
    if sys.argv[1:2] in (["receive"], ["renew"], ["medium"]):
        require(os.getuid() != 0, "use a dedicated unprivileged user")
        signal.alarm(180)
        config = json.loads(Path("/etc/spam-admin/channels.json").read_text())
        if sys.argv[1] == "receive":
            require(len(sys.argv) == 2 and os.environ.get("SSH_ORIGINAL_COMMAND") == "submit",
                    "only submit is allowed")
            ch = receive(config, sys.stdin.buffer.read(MAX + 1))
        elif sys.argv[1] == "renew":
            require(len(sys.argv) == 3, "renew CHANNEL")
            ch = receive(config, None, renew=sys.argv[2])
        else:
            require(len(sys.argv) == 4, "medium CHANNEL FILE.tar")
            ch = receive(config, None, renew=sys.argv[2], medium=sys.argv[3])
        print("OK", ch)
        return
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("snapshot", "enrol", "publish", "unpublish", "root", "sign", "rotate-targets"):
        p = sub.add_parser(action)
        p.add_argument("channel", choices=CHANNELS)
        p.add_argument("repo", type=Path)
        p.add_argument("pin", help="trusted SHA-256 of metadata/root/1.json")
        if action == "snapshot":
            p.add_argument("url")
            continue
        p.add_argument("output", type=Path)
        if action == "root":
            p.add_argument("envelope", type=Path)
            continue
        p.add_argument("key", type=Path)
        if action == "rotate-targets":
            for arg in ("root_key", "old", "new"):
                p.add_argument(arg, type=Path)
        if action == "enrol":
            p.add_argument("public", type=Path)
        if action == "publish":
            p.add_argument("publisher", type=Path)
            p.add_argument("archives", type=Path, nargs="+")
        if action == "unpublish":
            p.add_argument("package")
            p.add_argument("reason")
    p = sub.add_parser("package")
    p.add_argument("release", type=Path, help="directory with tree/, recipe/ and SHA256SUMS")
    p.add_argument("key", type=Path)
    p.add_argument("output", type=Path, help="existing directory for the signed archives")
    args = parser.parse_args()
    if args.action == "package":
        package(args)
    elif args.action == "snapshot":
        snapshot(args.url, args.channel, args.pin, args.repo.resolve())
    else:
        data = request(args)
        decode(data)
        with args.output.open("xb") as file:
            file.write(data)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if sys.argv[1:2] == ["receive"]:
            print("Release refused; verify the current repository before retrying.", file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
