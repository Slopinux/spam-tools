# SPAM tools

Source for the Slopinux package publishing toolkit. You can build both
executables, review the signing and transfer paths, and run a complete local
release cycle with disposable keys. No production credentials are needed.

| File in the toolkit | Source |
| --- | --- |
| `spam-trust` | [trust.rs](trust.rs), linked against the SPAM library using [host.mk](host.mk) |
| `spam` | [SPAM CLI and library](https://github.com/Slopinux/slopinux/tree/4b13e25ecb46fe40477cdc6831c329b4dbd200f3/spam), built by the distribution Makefile |
| `admin.py` | [Offline release preparation and receiver](admin.py) |
| `publisher.py` | [Online metadata download and SSH submission](publisher.py) |

`access.json` and `known_hosts` are site-specific inputs. Maintainers exchange
them privately and confirm fingerprints independently. Keep credentials, signing
keys, signed requests and deployment settings outside this checkout.

## Build and test

Use an ordinary user on x86-64 Linux. Install Git, GNU Make, GCC, GNU binutils,
Python 3.11+ and Rust (stable 1.96+ with `x86_64-unknown-linux-gnu`). See the
[distribution build dependencies](https://github.com/Slopinux/slopinux/blob/4b13e25ecb46fe40477cdc6831c329b4dbd200f3/docs/DEPENDENCIES.md).
Use a private working directory without spaces, on a filesystem that supports
`O_TMPFILE`, hard links and atomic directory exchange. Start with a clean clone.

```sh
git clone https://github.com/Slopinux/spam-tools.git
cd spam-tools
make deps
make -j4 check
```

`make deps` fetches these revisions under `build/`:

* `Slopinux/slopinux` — `4b13e25ecb46fe40477cdc6831c329b4dbd200f3`
* `Slopinux/slophello` — `71c5971816bef37f2ef4f4185ac8153037c3e382` (test inputs only)

Inspect the pinned sources before building. `make` alone builds and audits
`./spam` and `./spam-trust`. For offline builds, pass `SRC=/path/to/slopinux`
and, for the tests, `HELLO=/path/to/slophello` at those revisions. Use dedicated
checkouts: Make writes build products to the distribution's `build/` directory.
Use fresh build directories when changing compilers.

`make check` exercises all four channels in temporary directories. It adds a
second maintainer, publishes two signed package/recipe pairs, installs and
verifies them with SPAM, makes a medium, withdraws both versions, rotates keys and renews metadata.
Invalid signatures, missing archives, invalid paths, replays and packages that are
only for tests must fail without changing live files. The expected rejections print
diagnostics to stderr.

`make check-ssh` additionally requires OpenSSH client and server tools and
`/usr/bin/python3`. It starts a short-lived, unprivileged `sshd` on loopback,
using generated host and user keys and its own configuration. It checks shell
refusal, submission and replay rejection. It does not contact a production host.

## Compare with an extracted toolkit

```sh
make check-kit KIT=/absolute/path/to/extracted-toolkit
```

The comparison reads the four files listed above. It does not execute the
supplied programs. It compares bytes, so compiler, linker and toolchain builds
matter. The original build used `rustc 1.100.1 (20ddd0171 2026-11-25)`,
GCC 16.2.1 (20260810) and GNU binutils 2.47.

The first `spam-trust` binary contains an absolute Rust panic location.
New builds remap it to `spam-tools/trust.rs`. For the known original binary,
[check_kit.py](check_kit.py) verifies the binary digest, extracts its filename
label, rebuilds with that label, compares the complete executable and rebuilds
with the portable label. Run this separately from other builds in the same tree.
Matching bytes establish correspondence to these sources on that toolchain;
they do not establish that the signing code is secure.

## What needs a maintainer signature?

There are two distinct decisions for a `slophello` release:

1. The [tag workflow](https://github.com/Slopinux/slophello/blob/71c5971816bef37f2ef4f4185ac8153037c3e382/.github/workflows/release.yml#L51-L99)
   signs the binary package and recipe with the project's publisher key and
   attaches them to a GitHub Release.
2. To include them in the SPAM `dev` channel, **one** authorised maintainer
   reviews the pair and signs the updated `targets` metadata with their own
   `dev` targets key. The package and recipe keep their original signatures.
   The receiver checks the signed change and supplies `snapshot` and `timestamp`.
   A GitHub Release alone does not publish to `dev`.

### Packages that are only for tests

Some Slopinux programs are only for its tests, and no channel may have them (D-265 in the
[decisions](https://github.com/Slopinux/slopinux/blob/main/docs/DECISIONS.md)). Their
`package.toml` has a comment line that starts with `# Only for tests`. SPAM signs that file
unchanged into the package and the recipe, so the line is still there after signing.
Their prepared release also has a file `TEST-ONLY`, which signing leaves behind.

`admin.py package` signs the `tree/` and `recipe/` of a prepared release, with the same
result as `spam package`. It refuses, before it signs anything, if `TEST-ONLY` is there in
any form, if `SHA256SUMS` names it although it is missing, or if a `package.toml` has the line.
It does not compare the other files with `SHA256SUMS`: `release.py try` does.
`admin.py publish` refuses such an archive before it signs `targets`, and the receiver
refuses it again. An archive without the line looks like any other.

### Signing a prepared release

For a project whose CI holds no key, a maintainer signs the directory that its
`make release` wrote. `release` has `tree/`, `SHA256SUMS` and usually `recipe/`; `signed` must exist.

```sh
python3 -IB admin.py package release "$PACKAGE_KEY" signed
```

### Example for an authorised maintainer

Use the reviewed tools in a separate private working directory. On the online
machine, place the independently verified `access.json` and `known_hosts` beside
the tools. `publisher.py check` submits an intentionally invalid empty request
to confirm the restricted SSH endpoint. `publisher.py get dev dev-copy`
fetches metadata into a new directory. Use `python3 -IB` to run these scripts.

On the offline signing machine, compare the metadata with your last trusted
state and verify the release contents and provenance. Use the independently
trusted public key for the **project** that signed the package. `$PIN` is the
original SHA-256 of `metadata/root/1.json` for `dev`.

```sh
python3 -IB admin.py publish dev dev-copy "$PIN" release.json \
  "$DEV_TARGETS_KEY" "$SLOPHELLO_PUBLISHER_PUB" "$PACKAGE" "$RECIPE"
```

Transfer only the signed request back for submission. Run
`python3 -IB publisher.py send release.json` and verify the new state with an
independent SPAM client. A stale base requires a fresh download and review.
The receiver limits requests to 64 MiB including Base64 encoding.

## Metadata for an installation medium

A channel's `timestamp` is valid for 7 days, so an ISO with a plain copy of a channel could
install nothing after a week. For each ISO the server's operator makes metadata that is valid
for 31 days, as the user that also renews the channels:

```sh
python3 -IB admin.py medium core /absolute/path/core-medium.tar
```

The file must not exist. It has every root and the current `snapshot`, `targets` and
`repository.json`, but no packages: those are taken from the channel, and SPAM compares their
SHA-256 with `targets`. Nothing in it is secret.

The command refuses, without any change to the channel:

- a channel whose `root` or `targets` expires within the 31 days. SPAM needs all four roles to be
  valid, and the server signs only `snapshot` and `timestamp`. A maintainer signs `targets` again
  with `admin.py sign`, and both with `admin.py rotate-targets`;
- a file inside a directory of any channel, also through a link. In the public directory it would
  stop the next renewal.

The command also renews the channel, with higher versions than those on the medium. So a system
that was installed from the medium accepts the channel later, and a client that knows the
channel refuses the medium. If the channel could not be renewed, there is no file.

The price: for 31 days instead of 7, somebody who controls the network of a new system can show
it the channel as it was when the medium was made. The owners accepted one month
(D-284 in the [decisions](https://github.com/Slopinux/slopinux/blob/main/docs/DECISIONS.md)).

## Review boundaries

* `spam-trust verify NAME DIR PIN` boots trust from the original fingerprint
  and runs SPAM's metadata update checks. It does not persist the highest
  previously observed versions. Keep your last trusted state for comparison.
* `spam-trust enrol` is a one-time migration for version 1 repositories with
  one `root` and one `targets` key. It keeps existing keys, thresholds and expiry,
  adds one public key to each of those roles and emits a signed root envelope.
  It is unnecessary for normal releases. A 1-of-2 root policy lets either
  holder independently authorise trust changes, including replacing the other.
* `admin.py` uses temporary staged copies and SPAM's pending-release checks.
  The receiver expects a dedicated unprivileged account, protected configuration
  and a forced SSH command. Never give it offline root or targets keys.
  Site provisioning and migration scripts are outside this source distribution.

License: [MIT](LICENSE).
