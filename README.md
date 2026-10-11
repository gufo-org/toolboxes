# Gufo OCI Images for AMD Strix Halo and Strix Point

[![CI](https://github.com/gufo-org/toolboxes/actions/workflows/build_and_publish.yml/badge.svg)](https://github.com/gufo-org/toolboxes/actions/workflows/build_and_publish.yml)

Reproducible Docker and Podman images for local LLM inference, development,
and serving on AMD Ryzen AI Max (Strix Halo) and Ryzen AI 300 (Strix Point).
Images are built directly from pinned Nix flake derivations for `gfx1151` and
`gfx1150` and XDNA2; one image serves both, and the GPU it finds picks the
kernels.

Toolbx and Distrobox are not supported. The containers run as the dedicated
`gufo` user (UID/GID `1000:1000`) and contain no sudo or PAM stack.

## Images

| Image | Reference | Purpose |
| :--- | :--- | :--- |
| `gufo-runtime` | `ghcr.io/gufo-org/toolboxes/gufo-runtime:edge` | Gufo inference, serving, benchmarks, and diagnostics |
| `gufo-dev` | `ghcr.io/gufo-org/toolboxes/gufo-dev:edge` | Builds Gufo from source, profiling, and kernel tuning |

Stable releases publish immutable `X.Y.Z` tags plus the floating `X.Y` and
`latest` aliases. The rolling `edge` channel follows the Gufo revision pinned
by the daily dependency update. Rolling builds replace only `edge`; they never
advance `latest` or publish `sha-*` tags. The OCI label
`org.gufo.engine.revision` records the exact Gufo revision.

The daily update opens a dependency PR and merges it when repository rules
allow; pending required checks use auto-merge. The resulting push builds both
images. When Gufo has not changed, the daily job dispatches a build of current
`main` to recover failed publications. To retry manually, run `Build & Publish
Gufo OCI Images` on `main`. Stale builds cannot replace current images.

Weekly cleanup removes legacy versions whose tags are all `sha-*`, and untagged
versions older than 30 days. Versions sharing an `edge` or stable tag are
preserved; their legacy SHA tags disappear when that version becomes eligible
for cleanup. Cleanup never deletes a version carrying a non-SHA tag.

The stable release workflow also has Gufo build the Windows ZIP of the exact
release tag: it sends a `windows-release` dispatch to Gufo's
`windows-release.yml`, waits for that run and downloads the ZIP from it. It
attaches `gufo-vX.Y.Z-windows-x86_64.zip` and a SHA-256
checksum to the [Gufo release](https://github.com/gufo-org/gufo/releases).
The ZIP includes `gufo.exe` and its runtime DLLs; extract the entire archive
before running it. Use `gufo.exe serve` for the HTTP server.

The build runs in Gufo because Actions caches belong to the repository that
runs the workflow: there it restores Gufo main's compiler, vcpkg, IRON, NPU
design and Loom caches, where a build here started almost cold and took over an
hour. Configure `RELEASE_APP_CLIENT_ID` (variable) and
`RELEASE_APP_PRIVATE_KEY` (secret) for this repository, using the release app
installed on Gufo with Contents write and Actions read permissions. The job
mints its upload token after the build; existing release assets are never
overwritten. Use the manual stable release workflow with a Gufo tag to recover
a failed run. A rerun, or a new run for the same tag, waits for a queued,
running or successful Windows build of that tag at Gufo's current `main`
instead of starting another; `replace-windows-assets` always builds again.

The stable release workflow builds the release engine once, from the tagged
commit, and pushes it to `gufo.cachix.org`; the Linux archive and both images
substitute it. Configure `CACHIX_AUTH_TOKEN` (secret) for this repository. Only
that job receives it, and only on `main`. Its compiler cache is restored only
from earlier release engine builds, never from the Linux archive workflow,
which may compile any commit.

`Prune Actions Caches` keeps only the newest entry per cache prefix so the
repository stays under the 10 GB Actions cache limit.

Stable releases also add the Debian package to the signed APT repository at
`https://apt.gufo.blog` ([`gufo-org/apt`](https://github.com/gufo-org/apt)),
so Debian 13 hosts receive updates with `apt upgrade`. See
[`deb/README.md`](deb/README.md).

The community [AUR package](https://aur.archlinux.org/packages/gufo) is built
from a copy of its recipe on every Gufo release pull request, and each release
proposes the version bump to its maintainer. See [`aur/README.md`](aur/README.md).

Stable releases also attach `gufo-vX.Y.Z-linux-x86_64.tar.gz` and a SHA-256
checksum: the `gufo-runtime` image's engine with its whole runtime closure
(glibc, patched ROCm 10.1, XRT, FFmpeg), relocatable and runnable on any
glibc-based x86-64 distribution without ROCm or Nix installed. Extract it and
run `bin/gufo`. Each build is checked in clean Arch Linux, Fedora and Ubuntu
containers. See [`linux/README.md`](linux/README.md).

Gufo creates each release as a draft. Once the images are pushed and the
Windows, Debian and Linux assets are attached, the workflow publishes it, so a
release is never public without its assets. A `windows-only`, `deb-only` or
`linux-only` run doesn't publish: publish that draft by hand.

The examples use rootless Podman with `crun`. `--userns=keep-id:uid=1000,gid=1000`
maps the invoking host user to the image's `gufo` account, so writable bind
mounts work without changing their ownership. `--group-add keep-groups` carries
the caller's supplementary GPU groups into the container.

For Docker, omit `--userns=keep-id:uid=1000,gid=1000`, replace
`--group-add keep-groups` with numeric `--group-add` options for the GIDs owning
`/dev/kfd` and the AMD render node, and ensure writable bind mounts permit UID
1000. See [Docker](#docker) for complete commands.

## Pull

```sh
./refresh-toolboxes.sh all

# Or select the stable channel after a Gufo release is published.
./refresh-toolboxes.sh all latest

# Or pull one image directly.
podman pull ghcr.io/gufo-org/toolboxes/gufo-runtime:edge
```

## Gufo runtime

The container user needs the supplementary GIDs that own the host GPU device
nodes. On a typical system:

```sh
podman run --rm -it \
  --userns=keep-id:uid=1000,gid=1000 \
  --device /dev/kfd \
  --device /dev/dri \
  --device /dev/accel/accel0 \
  --group-add keep-groups \
  --ulimit memlock=-1 \
  -v /path/to/models:/models:ro \
  ghcr.io/gufo-org/toolboxes/gufo-runtime:edge \
  gufo diagnose
```

Replace `renderD128` if the AMD render node has another number.
`/dev/accel/accel0` is the XDNA NPU; omit it on hosts without one. Run a model by
replacing the final command, for example:

```sh
gufo bench --model /models/model.gguf -p 512 -n 128
```

### Extension modules

The runtime image carries the engine's extension SDK and its toolchain, so it
can build and load [extension modules](https://github.com/gufo-org/gufo/blob/main/docs/extension-modules.md)
(experimental). Mount Gufo's data folder so installed extensions survive the
container; it holds models and extensions, the same ones an installed Gufo uses:

```sh
mkdir -p ~/.local/share/gufo
podman run --rm -it \
  --userns=keep-id:uid=1000,gid=1000 \
  -v ~/.local/share/gufo:/home/gufo/.local/share/gufo \
  ghcr.io/gufo-org/toolboxes/gufo-runtime:edge \
  gufo extension install https://github.com/gufo-org/lfm3-gufo-extension@<revision>
```

Add the same mount to the run commands above to load the installed
extensions. Modules match one engine build: after pulling a new image, or when an
installed Gufo shares the folder, run `gufo extension update` with the folder
mounted.

## Development image

Mount a checkout owned by UID 1000 and start the default shell:

```sh
podman run --rm -it \
  --userns=keep-id:uid=1000,gid=1000 \
  --device /dev/kfd \
  --device /dev/dri \
  --device /dev/accel/accel0 \
  --group-add keep-groups \
  --ulimit memlock=-1 \
  -v "$PWD:/workspace" \
  -w /workspace \
  ghcr.io/gufo-org/toolboxes/gufo-dev:edge
```

That shell builds Gufo from source. The image carries a host C and C++ compiler,
`pkg-config`, `cmake`, `ninja`, GNU `make`, `python3` with `numpy` for the tests
CMake registers, `ffmpeg` and `ffprobe` for the media path, `gdb`,
`clang-format`, `clang-tidy`, `ccache`, and the development outputs of every
system and ROCm library Gufo discovers with `find_package`. Because a Nix image
has no `/opt/rocm` and no system `/usr/include`, the image configuration exports
`CMAKE_PREFIX_PATH`, `NIX_CC`, `PKG_CONFIG_PATH` and `HIP_DEVICE_LIB_PATH` instead, so
the repository presets configure with no extra flags.

The development tools come from the same nixpkgs that built the `gufo` binary in
the image: the flake follows `gufo-engine/nixpkgs` instead of resolving its own,
so one ROCm, one clang and one glibc are in the closure.

```sh
podman volume create gufo-ccache

podman run --rm -it \
  --userns=keep-id:uid=1000,gid=1000 \
  --device /dev/kfd --device /dev/dri --group-add keep-groups \
  --ulimit memlock=-1 \
  -v "$PWD:/workspace" -w /workspace \
  -v gufo-ccache:/home/gufo/.cache/ccache \
  ghcr.io/gufo-org/toolboxes/gufo-dev:edge

# Inside the container. Gufo compiles C and C++ through ccache when it is
# on PATH, so no launcher flag is needed.
cmake --preset release
cmake --build --preset release --parallel 8
./build/release/gufo diagnose   # reports gfx1151 and the pinned ROCm version
```

Mount `ccache` as a named volume, as above: `~/.cache/ccache` disappears with a
`--rm` container otherwise. The image exports the same cache policy as Gufo's
development shell, so the volume is the only state a rebuild needs. On Strix
Halo a wiped-tree `gpu-test` rebuild of all
173 registered tests took 112 s cold and 88 s with the cache warm at 313 of 313
C and C++ objects hit: HIP kernels recompile either way, so the cache pays off on
C++ edits and reconfiguration rather than on a full rebuild.

Configure prints eight informational lines about `libidn2` being required by
`libcurl`. CMake's FindPkgConfig mirrors `CMAKE_PREFIX_PATH` into pkg-config's
search path, `libcurl.pc` names requirements whose `.pc` files the image does not
list, and FindCURL resolves curl from that same prefix regardless, so the build is
unaffected. `-DPKG_CONFIG_USE_CMAKE_PREFIX_PATH=OFF` silences the report.

Following `gufo-engine/nixpkgs` also drops the second ROCm, clang and glibc every
image used to carry: measured on Strix Halo the development image is 6.98 GB
against the 10.54 GB published one, compiler, Python, ffmpeg and development
headers included, and the runtime image is 4.39 GB against 5.34 GB.

## Docker

Docker has no `keep-id` user namespace and no `keep-groups`, so pass the
numeric GID that owns the GPU device nodes and make writable bind mounts
accessible to UID 1000:

```sh
gpu_gid=$(stat -c '%g' /dev/kfd)

docker run --rm -it \
  --device /dev/kfd \
  --device /dev/dri \
  --device /dev/accel/accel0 \
  --group-add "$gpu_gid" \
  --ulimit memlock=-1 \
  -v /path/to/models:/models:ro \
  ghcr.io/gufo-org/toolboxes/gufo-runtime:edge \
  gufo diagnose
```

`diagnose` should report `gfx1151` (Strix Halo) or `gfx1150` (Strix Point) and
a loaded `amdgpu` driver. Run a prompt
or serve the OpenAI-compatible API with the same flags:

```sh
docker run --rm -it \
  --device /dev/kfd --device /dev/dri --device /dev/accel/accel0 \
  --group-add "$gpu_gid" \
  --ulimit memlock=-1 \
  -v /path/to/models:/models:ro \
  ghcr.io/gufo-org/toolboxes/gufo-runtime:edge \
  gufo prompt --model /models/model.gguf --prompt "Hello" --max-tokens 128

docker run --rm -p 8080:8080 \
  --device /dev/kfd --device /dev/dri --device /dev/accel/accel0 \
  --group-add "$gpu_gid" \
  --ulimit memlock=-1 \
  -v /path/to/models:/models:ro \
  ghcr.io/gufo-org/toolboxes/gufo-runtime:edge \
  gufo serve --model /models/model.gguf --host 0.0.0.0 --port 8080
```

The served model name comes from the GGUF, not from the file path; read it
from `/v1/models` and send that exact id in chat requests.

Hugging Face cache directories store their GGUFs as symlinks into
`blobs/`, so mount the repository root and reference the model through
`snapshots/<revision>/`. Mounting a snapshot directory alone leaves the
symlinks dangling and the model fails to open:

```sh
docker run --rm \
  --device /dev/kfd --device /dev/dri --device /dev/accel/accel0 \
  --group-add "$gpu_gid" \
  --ulimit memlock=-1 \
  -v /path/to/models--org--repo:/models:ro \
  ghcr.io/gufo-org/toolboxes/gufo-runtime:edge \
  gufo prompt --model /models/snapshots/<revision>/model.gguf --prompt "Hello"
```

For the development image, mount the checkout and start the default shell.
`hipcc` and CMake projects using `LANGUAGES HIP` compile for `gfx1151` without
extra flags. The image also carries the complete Gufo build toolchain; see
[Development image](#development-image).

```sh
docker run --rm -it \
  --device /dev/kfd \
  --device /dev/dri \
  --device /dev/accel/accel0 \
  --group-add "$gpu_gid" \
  --ulimit memlock=-1 \
  -v "$PWD:/workspace" \
  -w /workspace \
  ghcr.io/gufo-org/toolboxes/gufo-dev:edge
```

Bind mounts written by the container are owned by UID/GID `1000:1000` on the
host, because Docker maps the container user directly.

## Build locally with Nix

```sh
nix run .#stream-gufo-runtime | podman load
nix run .#stream-gufo-dev | podman load

# Docker loads the same streams.
nix run .#stream-gufo-runtime | docker load

nix build .#packages.x86_64-linux.gufo-runtime-image
```

## Host configuration and background serving

- [Host configuration](docs/host-configuration.md)
- [Quick start](docs/quickstart.md)
- [Quadlet service](docs/quadlet.md)
- [Podman systemd service](docs/systemd.md)

## License

MIT. See [LICENSE](LICENSE).

### Repairing an existing Windows release ZIP

After the Windows packaging fix is merged into Gufo `main`, an operator can
rebuild an older release without moving its source tag or republishing OCI images:

```sh
gh workflow run publish_release.yml --repo gufo-org/toolboxes --ref main \
  -f tag=v0.24.0 -f windows-only=true -f replace-windows-assets=true
```

This builds Gufo from the exact release tag using the current Windows packaging
workflow, verifies the ZIP checksum, and replaces both the Windows ZIP and its
`.sha256` asset. The asset download URLs remain the same; their contents and
checksums change. Replacement is explicit and defaults to disabled. Ordinary
release dispatches still reject existing assets. No Linux images or image tags
are changed when `windows-only` is enabled.

If Gufo enables immutable releases, this repair works only while the release is
still a draft: GitHub rejects asset changes on a published immutable release.
