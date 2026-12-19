# Gufo @VERSION@ for Linux x86-64

Relocatable Gufo for any glibc-based Linux distribution (Arch Linux, Fedora,
openSUSE, Ubuntu, Debian...) on AMD Strix Halo (`gfx1151`) and Strix Point
(`gfx1150`). Built from Gufo revision `@REVISION@`, the same Nix build of Gufo
and ROCm 10.1 as the `ghcr.io/gufo-org/toolboxes/gufo-runtime:@VERSION@` image.

## Run

```sh
tar -xzf gufo-v@VERSION@-linux-x86_64.tar.gz
gufo-v@VERSION@-linux-x86_64/bin/gufo diagnose
gufo-v@VERSION@-linux-x86_64/bin/gufo serve --help
```

Run `bin/gufo` from wherever the directory is; it can be moved or renamed as a
whole. Do not move or copy `bin/gufo` alone: it is a launcher script that
starts `bin/libexec/gufo` with the libraries in `runtime/`. To put it on
`PATH`, add the `bin` directory, or use a one-line script that runs it
(`exec /opt/gufo-v@VERSION@-linux-x86_64/bin/gufo "$@"`); a symbolic link to
`bin/gufo` does not work. `bin/gufo-server` is the same launcher.

## Requirements

- Linux x86-64 with the `amdgpu` kernel driver, `/dev/kfd` and
  `/dev/dri/renderD*`, and a user in the groups owning them (usually `render`
  and `video`). For the NPU, the `amdxdna` driver.
- The kernel, firmware, BIOS and GTT settings in
  [Gufo's host guide](https://github.com/gufo-org/gufo/blob/main/docs/install/host.md).

Nothing else: no ROCm, XRT, FFmpeg or Nix installation, and no particular
glibc. Every library comes from the archive, including glibc, ROCm with the
ROCr patch Gufo's Nix build applies, XRT and FFmpeg; nothing is read from
`/opt/rocm` or the host's library directories, so an installed ROCm neither
helps nor conflicts.

## Contents

| Path | What |
| :--- | :--- |
| `bin/gufo`, `bin/gufo-server` | Launchers |
| `bin/ffmpeg`, `bin/ffprobe` | Launchers for the bundled FFmpeg Gufo uses for media |
| `bin/libexec/` | The executables |
| `bin/share/` | Gufo's runtime data (NPU designs, evaluation data, licenses) |
| `bin/lib/gufo/` | Gufo's runtime modules (XRT, loaded on first NPU use) |
| `bin/manifest.json` | Revision, executable SHA-256 and library search path |
| `runtime/` | The bundled libraries, one directory per Nix store path |
| `LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md` | Gufo's licenses |
| `licenses/` | `SOURCES.md` (the written offer of source, and each component's derivation, upstream source and hash), `bundled.txt` (the bundled components), `closure.txt` (the full Nix closure they come from), and per component the license texts from its source and any license files it installs |

The runtime libraries keep only the GPU kernels for `gfx1150` and `gfx1151`.

## Limitations

- `gufo extension install` needs the extension SDK and a compiler, which the
  archive does not include; use the `gufo-runtime` image or a source build.
- Two defaults name a file in the build's install prefix, which the archive
  does not have. `gufo video` takes the H3 source manifest with
  `--manifest bin/share/gufo/models/minimax_h3/MINIMAX_H3_FL2VA_BF16.source-manifest.json`.
  `gufo eval` reads `tests/fixtures/eval/antirez-ds4.json` relative to the
  working directory first: copy `bin/share/gufo/eval/antirez-ds4.json` there
  and run it from that directory.
