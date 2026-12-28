"""Use throwaway keys only; no server or production state."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from unittest import mock

import admin as a


def spam(*args):
    p = subprocess.run([a.HERE / "spam", *args, "--json"], capture_output=True)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).decode()[:600])
    return json.loads(p.stdout)


def prepared_release(tools, hello, d, version):
    """A release of slophello, as CI of its repository prepares it with the SDK's release.py. The
    program is the one that SPAM's own tests use."""
    source = d / "hello"
    if not source.exists():
        shutil.copytree(hello, source, ignore=shutil.ignore_patterns(".git", "build", "sdk"))
        (source / "build").mkdir()
        shutil.copy2(tools / "build/bin/slophello", source / "build/slophello")
    sources = ["LICENSE", *(str(p.relative_to(source)) for p in sorted((source / "slophello").glob("*.[ch]")))]
    subprocess.run([sys.executable, "-BI", tools / "sdk/release.py", "prepare", "recipe", version, f"build/{version}",
                    "--sources", *sources, "--programs", "bin/slophello=build/slophello"],
                   cwd=source, check=True, stdout=subprocess.DEVNULL)
    return source / "build" / version


LINE = "# Only for tests: no official channel may have this package (D-265).\n"


def prepared(version, out, *, line=False):
    """The inputs in the directory version, with SHA256SUMS as release.py writes it."""
    shutil.copytree(version, out, ignore=shutil.ignore_patterns("*.slpkg", "*.slrecipe"))
    if line:
        for part in ("tree", "recipe"):
            file = out / part / "package.toml"
            file.write_text(LINE + file.read_text())
    write_sums(out)
    return out


def write_sums(out):
    (out / "SHA256SUMS").write_text("".join(
        f"{a.sha(file.read_bytes())}  {file.relative_to(out)}\n"
        for file in sorted(out.rglob("*")) if file.is_file() and file.name != "SHA256SUMS"))


def test_package(d, version, key):
    """admin.py package: signs an ordinary release, and nothing of one that is only for tests."""
    def package(release):
        out = d / f"{release.name}-signed"
        out.mkdir()
        r = subprocess.run([sys.executable, "-BI", a.HERE / "admin.py", "package", release, key, out],
                           capture_output=True, text=True)
        return r.returncode, r.stderr, sorted(out.iterdir())

    ordinary = prepared(version, d / "ordinary")
    code, error, archives = package(ordinary)
    assert code == 0 and [p.suffix for p in archives] in ([".slpkg", ".slrecipe"], [".slrecipe", ".slpkg"]), error
    # The same bytes as `spam package` signs.
    assert {p.read_bytes() for p in archives} == {
        p.read_bytes() for p in version.iterdir() if p.suffix in (".slpkg", ".slrecipe")}
    binary = prepared(version, d / "binary-only")
    shutil.rmtree(binary / "recipe")
    write_sums(binary)
    code, error, archives = package(binary)
    assert code == 0 and [p.suffix for p in archives] == [".slpkg"], error
    # A file of the package may have the mark's name in its own, or be called so in a directory.
    named = prepared(version, d / "named")
    for name in ("TEST-ONLY-NOTES.txt", "TEST-ONLY"):
        file = named / "tree/payload/share/doc" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("a text\n")
    write_sums(named)
    code, error, archives = package(named)
    assert code == 0 and len(archives) == 2, error
    # A package without files, such as slopbase: only package.toml, which names other packages.
    group = d / "group"
    (group / "tree").mkdir(parents=True)
    (group / "tree/package.toml").write_text(
        '[package]\nname = "group"\nversion = "1.0.0"\ndescription = "Installs slophello"\nlicense = "MIT"\n'
        'maintainer = "Slopinux"\narchitecture = ["x86_64"]\n\n[dependencies]\nruntime = ["slophello"]\n'
        'build = []\noptional = []\n')
    write_sums(group)
    code, error, archives = package(group)
    assert code == 0 and [p.suffix for p in archives] == [".slpkg"], error
    state = ["--root", d / "group-state"]
    spam("install", archives[0], "--with", next(version.glob("*.slpkg")), "--key", f"{key}.pub", *state)
    assert {p["name"] for p in spam("list", *state)} == {"group", "slophello"}

    def refused(case, change, expected, *, line=False):
        release = prepared(version, d / case, line=line)
        change(release)
        code, error, archives = package(release)
        assert code == 1 and not archives and all(str(e) in error for e in expected(release)), (case, error)

    def listed(release):
        (release / "TEST-ONLY").write_text("slophello is only for tests (D-265).\n")
        write_sums(release)

    def missing(release):
        listed(release)
        (release / "TEST-ONLY").unlink()

    def there(release):
        return "slophello is only for tests", f"there is {release / 'TEST-ONLY'}"

    refused("marked", listed, there, line=True)
    refused("listed", listed, there)
    refused("unlisted", lambda r: (r / "TEST-ONLY").write_text("x"), there)
    refused("empty", lambda r: (r / "TEST-ONLY").touch(), there)
    refused("link", lambda r: (r / "TEST-ONLY").symlink_to("nowhere"), there)
    refused("directory", lambda r: (r / "TEST-ONLY").mkdir(), there)
    refused("missing", missing, lambda r: (
        "slophello is only for tests", f"{r / 'SHA256SUMS'} names TEST-ONLY, which is missing"))
    # Removed from both: package.toml still says it, also when only one of the two does.
    refused("removed", lambda r: None, lambda r: (
        "slophello is only for tests", r / "tree/package.toml"), line=True)
    refused("recipe-line", lambda r: shutil.copyfile(version / "tree/package.toml", r / "tree/package.toml"),
            lambda r: ("slophello is only for tests", r / "recipe/package.toml"), line=True)
    refused("no-sums", lambda r: (r / "SHA256SUMS").unlink(), lambda r: (
        f"{r / 'SHA256SUMS'}: missing, so this is not a prepared release",))
    refused("no-recipe", lambda r: shutil.rmtree(r / "recipe"), lambda r: (r / "recipe/package.toml",))


def test_medium(d, live, config, name, pin):
    """An installation medium: metadata for a month, and a channel that is newer than it."""
    def state(repo):
        head = a.signed(repo / "repository.json")
        return head, a.signed(repo / f"metadata/snapshot/{head['snapshot']['version']}.json")

    def days(document):
        return (document["expires"] - time.time()) / 86400

    def refused(message, file=d / "medium.tar"):
        before = {path: path.read_bytes() for path in live.rglob("*") if path.is_file()}
        try:
            a.receive(config, None, renew=name, medium=file)
        except (OSError, ValueError) as error:
            assert message in str(error), error
        else:
            raise AssertionError("made a medium: " + message)
        assert {path: path.read_bytes() for path in live.rglob("*") if path.is_file()} == before
    known = ["--root", d / "known"]
    old = state(live)
    file = d / "medium.tar"
    # The channel did not get its newer versions, so there is no medium either.
    with mock.patch.object(a, "exchange", side_effect=OSError("no exchange")):
        refused("no exchange")
    assert not file.exists()
    a.receive(config, None, renew=name, medium=file)
    refused("exists already")
    (d / "to-nowhere").symlink_to(d / "nowhere")
    refused("exists already", d / "to-nowhere")

    medium = d / "medium"
    with tarfile.open(file) as tar:
        tar.extractall(medium, filter="data")
    assert a.verify(medium, name, pin) == a.verify(live, name, pin)
    for before, there, now in zip(old, state(medium), state(live)):
        assert (there["version"], now["version"]) == (before["version"] + 1, before["version"] + 2)
        assert 30.9 < days(there) <= 31
    assert [round(days(document)) for document in state(live)] == [7, 30]
    assert a.metadata(medium) == a.metadata(live)
    assert {path.name for path in medium.iterdir()} == {"metadata", "repository.json"}

    # A system that was installed from the medium goes on with the channel, but not back.
    shutil.copytree(live / "packages", medium / "packages")
    spam("repo", "add", name, medium, "--root-sha256", pin, *known)
    # The earliest date of all four roles, as the client sees it.
    [repository] = spam("repo", "list", *known)
    assert 30.9 < (repository["expires"] - time.time()) / 86400 <= 31, repository
    spam("install", "--binary", "slophello@1.0.0", *known)
    spam("repo", "remove", name, *known)
    spam("repo", "add", name, live, "--root-sha256", pin, *known)
    spam("install", "--binary", "slophello@1.0.1", *known)
    spam("repo", "remove", name, *known)
    try:
        spam("repo", "add", name, medium, "--root-sha256", pin, *known)
    except RuntimeError as error:
        assert "older" in str(error) or "rollback" in str(error), error
    else:
        raise AssertionError("went back to the medium")


def test_medium_refusals(d, live, config, name, pin, offline):
    """No medium that stops working before its month, and none inside a channel's directories.
    Each case uses a copy of the channel."""
    def channel(case):
        """A copy of the channel, and a function that signs one role again, valid for some days."""
        here = d / case
        here.mkdir()
        (here / "work").mkdir(mode=0o700)
        shutil.copytree(live, here / "live")
        copied = {name: {**config[name], "live": str(here / "live"), "work": str(here / "work")}}

        def renew(role, days):
            copy = here / f"signed-{role}-{days}"
            shutil.copytree(here / "live", copy)
            data = here / f"{role}-{days}.json"
            if role == "root":
                spam("key", "generate", here / "next-root")
                spam("repo", "rotate-key", copy, "--root-sha256", pin, "--role", "root", "--old", offline / "root.pub",
                     "--new", here / "next-root.pub", "--signing-key", offline / "second-root", *a.expiry("root", days))
                request = argparse.Namespace(action="root", channel=name, repo=here / "live", pin=pin,
                                             envelope=copy / "metadata/root/3.json")
            else:
                request = argparse.Namespace(action="sign", channel=name, repo=here / "live", pin=pin,
                                             key=offline / "second-targets")
            expiry = a.expiry
            with mock.patch.object(a, "expiry", lambda part, ordinary: expiry(part, days if part == role else ordinary)):
                data = a.request(request)
            a.receive(copied, data)
        return here, copied, renew

    def refused(here, copied, file, message):
        def everything():
            return {path: path.read_bytes() if path.is_file() else None for path in here.rglob("*")}
        before = everything()
        try:
            a.receive(copied, None, renew=name, medium=file)
        except (OSError, ValueError) as error:
            assert message in str(error), error
        else:
            raise AssertionError(f"made a medium: {file}: {message}")
        # The lock is all that a refusal may leave, and it is there since the first request.
        assert everything() == before, message

    for role, other in (("root", "targets"), ("targets", "root")):
        here, copied, renew = channel(f"short-{role}")
        renew(role, 30)
        refused(here, copied, here / "medium.tar", f"{role} expires on ")
        try:
            a.receive(copied, None, renew=name, medium=here / "medium.tar")
        except ValueError as error:
            assert other not in str(error) and "a maintainer must sign" in str(error), error
        a.receive(copied, None, renew=name)  # an ordinary renewal still works
    # Just long enough, and what a client then says about the medium.
    renew("targets", 32)
    a.receive(copied, None, renew=name, medium=here / "medium.tar")
    with tarfile.open(here / "medium.tar") as tar:
        tar.extractall(here / "medium", filter="data")
    known = ["--root", here / "known"]
    spam("repo", "add", name, here / "medium", "--root-sha256", pin, *known)
    [repository] = spam("repo", "list", *known)
    assert 30.9 < (repository["expires"] - time.time()) / 86400 <= 31, repository

    here, copied, renew = channel("place")
    a.receive(copied, None, renew=name)
    other = here / "other-live"
    other.mkdir()
    another = next(channel for channel in a.CHANNELS if channel != name)
    copied[another] = {"live": str(other), "work": str(here / "other-work"), "keys": str(here / "other-keys")}
    (here / "alias").symlink_to(here / "live/metadata")
    (here / "other-alias").symlink_to(other)
    for place in ("live", "live/metadata", "alias", "alias/..", "work", "other-live", "other-alias"):
        refused(here, copied, here / place / "medium.tar", "a directory of a channel")
    refused(here, copied, here / "missing/medium.tar", "No such file or directory")
    for name_missing in ("", f"{here}/new/", f"{here}/new/medium.tar/"):
        refused(here, copied, name_missing, "the medium needs the name of a new file")

    # The same through the command line, as the server's operator calls it. An unset variable in
    # quotes gives an empty name, which must not renew the channel and then say OK.
    kit = here / "kit"
    kit.mkdir()
    for program in ("spam", "spam-trust"):
        shutil.copy2(a.HERE / program, kit)
    (kit / "admin.py").write_text((a.HERE / "admin.py").read_text().replace("/etc/spam-admin/", f"{kit}/"))
    (kit / "channels.json").write_text(json.dumps(copied))

    def command(*args):
        r = subprocess.run([sys.executable, "-BI", kit / "admin.py", *args], capture_output=True, text=True, cwd=here)
        return r.returncode, r.stdout, r.stderr

    def trees():
        return {path: path.read_bytes() for tree in ("live", "work") for path in (here / tree).rglob("*") if path.is_file()}
    before = trees()
    for args in (("medium", name, ""), ("medium", name), ("medium", "", here / "medium.tar"), ("renew", "")):
        code, out, error = command(*args)
        assert code == 1 and not out and error.startswith("Error: ") and trees() == before, (args, code, out, error)
    assert command("renew", name) == (0, f"OK {name}\n", "") and trees() != before
    assert command("medium", name, here / "by-command.tar")[0] == 0 and (here / "by-command.tar").is_file()
    a.receive(copied, None, renew=name)
    a.receive(copied, None, renew=name, medium=here / "medium.tar")


def test_mark(tools):
    """The line that release.py writes is the one that admin.py refuses."""
    text = (tools / "sdk/release.py").read_text()
    assert re.search(r'^TEST_ONLY_LINE = "(.*)"$', text, re.M)[1] + "\n" == LINE and LINE.startswith(a.TEST_ONLY_LINE)
    assert re.search(r'^TEST_ONLY = "(.*)"$', text, re.M)[1] == a.TEST_ONLY


def test(base, name, tools, hello):
    d = base / name
    d.mkdir()
    live, keys, work, offline, pub = (d / n for n in ("live", "online", "work", "offline", "pub"))
    for folder in (keys, work, offline, pub):
        folder.mkdir(mode=0o700)
    options = []
    for role in ["root", *a.ROLES]:
        f = (keys if role in ("snapshot", "timestamp") else offline) / role
        spam("key", "generate", f)
        options += ["--role-key", f"{role}={f}.pub", *a.expiry(role, 400), "--signing-key", f]
    pin = spam("repo", "create", live, "--name", name, *options)["root_sha256"]
    config = {name: dict(live=str(live), work=str(work), keys=str(keys), pin=pin)}
    for role in ["targets", "root"]:
        spam("key", "generate", offline / f"second-{role}")
        file = pub / f"{name}-{role}.pub"
        shutil.copyfile(offline / f"second-{role}.pub", file)
        shutil.copyfile(file, keys / f"{role}.pub")
        with (pub / "SHA256SUMS").open("a") as out:
            print(a.sha(file.read_bytes()), file.name, file=out)

    def cli(action, *args):
        output = d / "send.json"
        output.unlink(missing_ok=True)
        snapshot = d / "snapshot"
        if snapshot.exists():
            shutil.rmtree(snapshot)
        shutil.copytree(live, snapshot, ignore=shutil.ignore_patterns("packages", "recipes"))
        r = subprocess.run([sys.executable, "-BI", a.HERE / "admin.py", action, name, snapshot, pin, output, *args],
                           capture_output=True)
        if r.returncode:
            raise RuntimeError(r.stderr.decode())
        return output.read_bytes()

    def refused(data, message=""):
        def hashes():
            return {file: a.sha(file.read_bytes()) for file in live.rglob("*") if file.is_file()}
        before = hashes()
        try:
            a.receive(config, data)
        except (ValueError, subprocess.CalledProcessError) as error:
            assert hashes() == before and message in str(error), error
            return
        raise AssertionError("accepted invalid request")

    client = ["--root", d / "client"]
    spam("repo", "add", name, live, "--root-sha256", pin, *client)
    spam("repo", "update", name, *client)
    spam("key", "generate", offline / "publisher")
    signed = cli("enrol", offline / "root", pub)
    wrong = json.loads(signed)
    doc = json.loads(base64.b64decode(wrong["files"]["root.json"]))
    doc["signed"] += " "
    wrong["files"] = a.encode({"root.json": json.dumps(doc).encode()})
    refused(json.dumps(wrong).encode())
    a.receive(config, signed)
    refused(signed)
    assert a.verify(live, name, pin) == 2
    spam("repo", "update", name, *client)
    for v, signer in (("1.0.0", "second-targets"), ("1.0.1", "targets")):
        version = prepared_release(tools, hello, d, v)
        opts = ["--sign-key", offline / "publisher", "--output", version]
        binary = spam("package", version / "tree", *opts)["package"]
        recipe = spam("package", version / "recipe", "--recipe", *opts)["recipe"]
        # Signed by hand with `spam package`, a package that is only for tests has no file
        # TEST-ONLY any more, but still the line. Each archive is refused alone too.
        marked = prepared(version, d / f"{v}-marked", line=True)
        marked_binary = spam("package", marked / "tree", "--sign-key", offline / "publisher",
                             "--output", marked)["package"]
        marked_recipe = spam("package", marked / "recipe", "--recipe", "--sign-key", offline / "publisher",
                             "--output", marked)["recipe"]
        for archives in ([marked_binary, recipe], [binary, marked_recipe]):
            wrong = next(path for path in archives if str(marked) in path)
            try:
                # The key does not exist: the refusal comes before anything is signed.
                cli("publish", offline / "no-key", offline / "publisher.pub", *archives)
            except RuntimeError as error:
                assert f"slophello is only for tests, so no channel may have it: package.toml in {wrong}" \
                    in str(error), error
            else:
                raise AssertionError("prepared a release that is only for tests")
            assert not (d / "send.json").exists()
            # The receiver refuses it too, if older tools signed it.
            with mock.patch.object(a, "refuse_marked_archive"):
                old = a.request(argparse.Namespace(
                    action="publish", channel=name, repo=d / "snapshot", pin=pin, key=offline / signer,
                    publisher=offline / "publisher.pub", archives=[Path(path) for path in archives]))
            refused(old, "slophello is only for tests")
        data = cli("publish", offline / signer, offline / "publisher.pub", binary, recipe)
        bad = json.loads(data)
        bad["files"]["../forbidden"] = ""
        refused(json.dumps(bad).encode())
        bad = json.loads(data)
        bad["files"] = {k: v for k, v in bad["files"].items() if not k.endswith(".slpkg")}
        refused(json.dumps(bad).encode())
        bad = json.loads(data)
        doc = json.loads(base64.b64decode(bad["files"]["targets.json"]))
        doc["signed"] += " "
        bad["files"].update(a.encode({"targets.json": json.dumps(doc).encode()}))
        refused(json.dumps(bad).encode())
        a.receive(config, data)
        refused(data)
        if name == "dev" and v == "1.0.0":
            packages = d / "packages"
            packages.mkdir()
            test_package(packages, version, offline / "publisher")
        spam("repo", "update", name, *client)
        spam("install", "--binary", "slophello", *client)
        spam("verify", "slophello", *client)
    a.receive(config, None, renew=name)
    spam("repo", "update", name, *client)
    assert len(a.metadata(live)) == 4
    test_medium(d, live, config, name, pin)
    test_medium_refusals(d, live, config, name, pin, offline)
    spam("repo", "update", name, *client)
    for v, signer in (("1.0.1", "second-targets"), ("1.0.0", "targets")):
        a.receive(config, cli("unpublish", offline / signer, f"slophello@{v}", "test withdrawal"))
        spam("repo", "update", name, *client)
    assert not a.metadata(live)
    # Second maintainer can authorise a root-only key rotation independently.
    spam("key", "generate", offline / "replacement")
    copy = d / "rotation"
    shutil.copytree(live, copy)
    spam("repo", "rotate-key", copy, "--root-sha256", pin, "--role", "root",
         "--old", offline / "root.pub", "--new", offline / "replacement.pub",
         "--signing-key", offline / "second-root", *a.expiry("root", 390))
    a.receive(config, cli("root", copy / "metadata/root/3.json"))
    assert a.verify(live, name, pin) == 3
    spam("repo", "update", name, *client)
    spam("key", "generate", offline / "new-targets")
    a.receive(config, cli("rotate-targets", offline / "second-targets", offline / "second-root",
                          offline / "targets.pub", offline / "new-targets.pub"))
    assert a.verify(live, name, pin) == 4
    spam("repo", "update", name, *client)
    a.receive(config, cli("sign", offline / "new-targets"))
    spam("repo", "update", name, *client)
    print(name, "OK")


if __name__ == "__main__":
    os.umask(0o077)
    if not __debug__ or os.getuid() == 0:
        raise RuntimeError("run as an ordinary user without -O")
    test_mark(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory(dir=a.HERE) as tmp:
        for ch in a.CHANNELS:
            test(Path(tmp), ch, Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
