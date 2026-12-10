# Debian releases

The stable release workflow builds `gufo_<version>-1_amd64.deb` and its SHA-256
checksum from the exact Gufo release tag, tests installation and removal in a
fresh Debian container, and attaches both files to that release in
`gufo-org/gufo`. Publishing uses the same GitHub App as the Windows release.
For a manual Debian-only release, run `Publish Stable Gufo Releases` with
`tag=vX.Y.Z` and `deb-only=true`. To replace existing Debian assets explicitly,
also set `replace-deb-assets=true`. Windows and OCI jobs are skipped in this mode.
Existing release assets are never overwritten automatically.

The package targets Debian 13 (trixie), amd64, and AMD Strix Halo (gfx1151) or Strix Point (gfx1150).
It contains the executable, upstream-installed runtime data, and licenses.
It starts no service, downloads no models, and requires no Nix installation.

The native build uses AMD's ROCm 10.1 Debian 13 packages, including the
`gfx1150` and `gfx1151` BLAS kernel libraries. The builder installs the missing header-only
libraries from the pinned upstream 10.1 source release. It does not include the additional ROCr patch
applied by the Nix build, so it is not identical to the OCI runtime.
For the XDNA NPU, the builder compiles XRT and its amdxdna plugin with
xdna-driver's scripts, at the pair Gufo's Nix build pins and with the same
heap patch (no memlock limit needed). The package ships a private copy of the
three XRT libraries in `/usr/lib/gufo/xrt/lib`, so it needs no XRT package and
never conflicts with one in `/opt/xilinx/xrt`. Releases with Gufo's NPU module
link XRT only from `/usr/lib/gufo/libgufo_npu_xrt.so`, loaded on first NPU use. The NPU itself needs only the
kernel's `amdxdna` driver.
The builder also provides rustup; `build-deb` installs the Rust toolchain and
components selected by the release's `rust-toolchain.toml` before configuring
CMake. Releases without that file skip the Rust toolchain download.

## APT repository

Once the release is public, the `publish-apt` job adds the package to the
signed APT repository at <https://apt.gufo.blog>, maintained in
[`gufo-org/apt`](https://github.com/gufo-org/apt). `deb/publish-apt` sends a
repository dispatch with the release asset URL and SHA-256 and waits until the
index serves that version. `deb/verify-apt` then installs the keyring package
in a fresh runtime container, installs the previous version, upgrades to the
release and removes everything. Publishing a version again with the same
package is a no-op. A different package for a version already in the
repository fails: clients hold the published hash, so release a new package
revision instead of using `replace-deb-assets`. The job needs the release app
installed on `gufo-org/apt` with Contents write. For a `deb-only` run of a
draft release, publish the draft, then rerun the job.

## Build and verify locally

```sh
docker build --target builder -t gufo-deb-builder -f deb/Dockerfile deb
docker build --target runtime -t gufo-deb-runtime -f deb/Dockerfile deb
mkdir -p /tmp/gufo-deb-release
docker run --rm --memory 12g --memory-swap 12g -v "$PWD:/work:ro" -v /tmp/gufo-deb-release:/out \
  gufo-deb-builder deb/build-deb v0.27.0 /out
docker run --rm -v "$PWD:/work:ro" -v /tmp/gufo-deb-release:/out:ro gufo-deb-runtime \
  deb/verify-deb /out/gufo_0.27.0-1_amd64.deb 0.27.0
```

The builder defaults to two compiler jobs; pass `-e JOBS=...` to change it.
To reuse compiled objects between builds, mount a directory and pass
`-e CCACHE_DIR=...` pointing at it: `build-deb` then compiles C, C++ and HIP
through ccache.

In CI the builder and runtime layers are cached in
`ghcr.io/gufo-org/toolboxes/gufo-deb-cache` (one tag per target), so only the
stages after a Dockerfile change rebuild, and the ccache directory is kept in
the Actions cache under `gufo-deb-ccache-v1-`.

## Installation

Configure AMD's ROCm apt repository before installing: the package declares
ROCm runtime dependencies rather than bundling them. See the `base` stage in
`Dockerfile` for the repository and signing-key configuration used by the build.
Then install from the APT repository, as described in
[`gufo-org/apt`](https://github.com/gufo-org/apt#install), or run
`sudo apt install ./gufo_<version>-1_amd64.deb` with a downloaded package.
Start Gufo manually.

The files here have these responsibilities: `Dockerfile` defines the build and
clean test environments, `build-deb` builds and packages a release,
`verify-deb` checks the installed artifact, `publish-apt` and `verify-apt`
publish it to the APT repository and check the result, and this README
documents usage.
Release dispatch and publishing remain in the existing stable release workflow.
