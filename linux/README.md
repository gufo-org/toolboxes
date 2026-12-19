# Linux release archive

The stable release workflow attaches `gufo-vX.Y.Z-linux-x86_64.tar.gz` and its
SHA-256 checksum to the Gufo release, beside the Debian package and the
Windows ZIP (gufo-org/gufo#2160). It runs on any glibc-based x86-64
distribution without ROCm, XRT, FFmpeg or Nix installed, so hosts the Debian
package does not fit (Arch Linux, Fedora, openSUSE, older Ubuntu) and
supervisors that start a pinned executable directly, without a container,
can use it.

## What it contains

The archive holds the engine of the `gufo-runtime` release image: the
`gufo-release` package of this flake, the same derivation the image's
`gufo-runtime-release-image` contains, so the archive and the image run the
same build of Gufo, ROCm 10.1 (with the ROCr patch Gufo's Nix build applies),
XRT and FFmpeg. Unlike the Debian package, it depends on nothing on the host
but the kernel's `amdgpu` (and, for the NPU, `amdxdna`) driver.

`build-tarball` packs it with Gufo's own `tools/ci/linux_artifact.py` from the
same Gufo revision, the packer whose output Gufo's devlab GPU hosts run
without Nix:

- `bin/gufo` (and `bin/gufo-server`, `bin/ffmpeg`, `bin/ffprobe`) is a POSIX
  shell launcher that runs `bin/libexec/<name>` through the closure's glibc
  loader, with a `--library-path` that lists the patched ROCr first and then
  the rest of the bundled closure. Nothing is loaded from the host's library
  directories or `/opt/rocm`, and nothing records the extraction directory,
  so the directory can be moved as a whole.
- `runtime/` holds the closure's shared libraries, one directory per Nix
  store path, with only the `gfx1150` and `gfx1151` rocBLAS and hipBLASLt
  kernels (1.1 GB unpacked, 373 MB compressed for 0.43.0).
- `bin/share/` and `bin/lib/gufo/` are the package's runtime data and modules,
  `bin/manifest.json` records the revision, the executable's SHA-256 and the
  library search path.
- Licenses: Gufo's `LICENSE`, `NOTICE` and `THIRD_PARTY_NOTICES.md` at the
  top, and `licenses/` with `bundled.txt` (the bundled store paths),
  `closure.txt` (the full runtime closure) and, for each bundled component,
  the license files it installs plus the license texts of its own source
  (`<component>/source/`: COPYING, LICENSE, NOTICE and similar files, up to
  three directories deep, outside test and example trees). `collect-licenses`
  takes those from each component's `src` in the derivation graph of
  `.#gufo-release` and writes `SOURCES.md`: a written offer of the
  corresponding source for three years, the Gufo and Toolboxes revisions that
  rebuild everything, and per component its derivation, upstream URL,
  revision and hash. A component without any license text fails the build.
- `README.md`, from `README.tarball.md`: usage, requirements and limitations.

The archive is reproducible for a given engine build: sorted entries, owner
0, the Gufo commit time as every mtime, and `gzip -n`.

## Release flow

`linux_tarball.yml` is a reusable workflow with a Gufo ref: it builds
`.#gufo-release` with Nix (dependencies come from `gufo.cachix.org`; only
Gufo itself compiles), runs `build-tarball`, then `verify-tarball` in clean
`archlinux:base`, `fedora:latest` and `ubuntu:24.04` containers, and keeps the
archive as an Actions artifact. `verify-tarball` checks the checksum and
layout, that the executables resolve every library inside the archive, the
version, `gufo --help`, the bundled FFmpeg, the licenses (a license text and
a `SOURCES.md` entry for every bundled component) and `gufo diagnose`
(hosted runners have no GPU, so a failing diagnose only fails when
`/dev/kfd` exists), and runs it again after moving the directory.

`publish_release.yml` calls it for the release tag in parallel with the Debian
and image jobs (`build-linux`), and `publish-linux` attaches the archive and
checksum to the draft release before `publish-release` makes it public.
For a manual Linux-only run, start `Publish Stable Gufo Releases` with
`tag=vX.Y.Z` and `linux-only=true`; add `replace-linux-assets=true` to replace
assets already attached. Pull requests here that change the archive build it
from Gufo main; run `Build Linux Archive` by hand for any tag or commit.

## Build and verify locally

```sh
git clone --depth 1 --branch v0.43.0 https://github.com/gufo-org/gufo.git /tmp/gufo-src
nix build --override-input gufo-engine github:gufo-org/gufo/v0.43.0 .#gufo-release --out-link /tmp/gufo-release
linux/build-tarball /tmp/gufo-src /tmp/gufo-release /tmp/gufo-linux
docker run --rm -v "$PWD:/work:ro" -v /tmp/gufo-linux:/release:ro archlinux:base \
  /work/linux/verify-tarball /release/gufo-v0.43.0-linux-x86_64.tar.gz 0.43.0
```

Add `--device /dev/kfd --device /dev/dri --device /dev/accel` to run
`gufo diagnose` against the GPU and NPU.

The files here have these responsibilities: `build-tarball` packs and
archives a built engine, `collect-licenses` gathers the bundled components'
license texts and writes `SOURCES.md`, `verify-tarball` checks the archive in a clean
distribution, `README.tarball.md` is the archive's own README, and this file
documents the build.
