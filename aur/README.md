# Arch Linux (AUR)

The [`gufo` AUR package](https://aur.archlinux.org/packages/gufo) is maintained
by Radu Potop from his recipe repository on Codeberg,
[`radupotop/pkgbuilds`](https://codeberg.org/radupotop/pkgbuilds/src/branch/main/gufo).
Until a Gufo maintainer has an AUR account, Gufo supports that package in two
ways (gufo-org/gufo#1721):

1. Gufo's release pull request builds this copy of the recipe in a clean Arch
   Linux container, so a release that breaks it fails before it is tagged.
2. After the release is published, a pull request on Codeberg bumps `pkgver`,
   `sha256sums` and `.SRCINFO`. The maintainer merges it and pushes to the AUR.

The files here have these responsibilities: `gufo/` is the recipe copy,
`codeberg-base` names the Codeberg commit it was last synced with, `Dockerfile`
defines the clean build environment, `build-aur` builds, checks, installs and
runs the package, `update-pkgbuild` sets the release fields of a recipe, and
`propose-codeberg` opens the Codeberg pull request.

## The recipe copy

`gufo/` holds `PKGBUILD`, `.SRCINFO`, `.nvchecker.toml` and `.gitignore` as in
Codeberg's `gufo/` directory. The release fields (`pkgver`, `pkgrel`,
`sha256sums`) don't need to follow releases here; the build and the proposal
set them. Change the rest of the recipe here when a release needs it, and
regenerate `.SRCINFO` with `makepkg --printsrcinfo > .SRCINFO` (or the
`docker run ... makepkg --printsrcinfo` line in `propose-codeberg`); the build
fails when the two disagree.

When the maintainer changes the recipe on Codeberg, copy the change into
`gufo/` and set `codeberg-base` to that Codeberg commit. The proposal compares
both sides with that commit, ignoring the release fields:

| Changed since `codeberg-base` | Proposal |
| --- | --- |
| Neither, or only Codeberg | Codeberg's recipe with the new release fields |
| Only `gufo/` | `gufo/` with the new release fields: the pull request carries the change |
| Both, to the same recipe (Codeberg merged a carried change) | Codeberg's recipe with the new release fields |
| Both, differently | None: the job fails until `gufo/` and `codeberg-base` are synced |

So a recipe fix made here reaches the AUR with the next release, and an edit
made on Codeberg is never reverted.

## Release pull request build

Gufo's `arch-package.yml` calls `aur_build.yml` here for every release pull
request (the only pull requests that change `version.txt`), and the release
waits for the check `Arch Linux package / Build AUR recipe`. The job archives
the pull request's source as GitHub will serve the release tarball, then
`build-aur` runs in a clean Arch Linux container:

- it checks that `.SRCINFO` matches `PKGBUILD`;
- `makepkg --syncdeps` builds with only `base-devel`, ccache and the recipe's
  dependencies installed, as in a clean chroot, so a missing `makedepends`
  entry fails;
- namcap checks the recipe and the package and fails on errors;
- the package installs, `gufo --version` reports the release version, and the
  package removes cleanly.

The recipe comes from Toolboxes `main`, so merge a recipe fix here and rerun
the failed Gufo check. A Toolboxes pull request that changes the recipe or the
build runs the same build against Gufo `main` first, so it can't break the
next release unnoticed. Run `Build AUR Package` by hand with a Gufo tag or
commit to check one outside a release. The job takes the ROCm packages from the
Arch mirrors on each run (about 3 GB) and keeps its ccache directory in the
calling repository's Actions cache: a rerun on the same release pull request
reuses it, and Gufo's cache pruning drops it with the pull request. Every
compile path contains the versioned source directory (`gufo-VERSION`), so
only a build of the same version hits. After each release Gufo runs the build
on `main` with the `version` input set to the predicted next version, which
leaves a `main` entry that the next release pull request restores. HIP
sources compile through Gufo's `cmake/hip_ccache_device.py`, which adds their
preprocessed host and device passes to the key: ccache alone records no
headers for a HIP compile and would reuse an object after a header changed.

To build locally (the release fields follow the version given; without a
tarball, makepkg downloads the release from GitHub):

```sh
docker build -t gufo-aur-builder -f aur/Dockerfile aur
mkdir -p /tmp/gufo-aur
docker run --rm --memory 14g --memory-swap 14g -e JOBS=4 \
  -v "$PWD:/work:ro" -v /tmp/gufo-aur:/out -w /work gufo-aur-builder \
  aur/build-aur 0.41.0 /out
```

Add `-e CCACHE_DIR=/ccache -v <dir>:/ccache` to reuse compiler output, and a
third argument (a tarball mounted into the container) to build unreleased
source.

## Codeberg pull request

After `Publish Stable Gufo Releases` publishes a release, its `propose-aur` job
calls `aur_propose.yml`, which runs `propose-codeberg`. It downloads the release
tarball, computes its SHA-256, skips when Codeberg already packages that
version or a newer one, applies the release fields, regenerates `.SRCINFO` and
pushes to `refs/for/main/gufo-<version>` with Forgejo's
[AGit flow](https://forgejo.org/docs/latest/user/agit-support/). That opens a
pull request titled `gufo: update to <version>` without a fork and without
write access to the maintainer's repository; running it again for the same
version updates that pull request.

A push cannot set assignees, so the script then assigns the pull request to
the maintainer (`radupotop`) through the Codeberg API, which makes Codeberg
notify them. That needs write access to the maintainer's repository and the
`write:issue` token scope; if it fails, the job warns and the pull request
stays open unassigned. Set `CODEBERG_ASSIGNEE` to another account, or to an
empty value to skip it.

It needs a Codeberg account for Gufo:

- `CODEBERG_USER` (repository variable): the account name.
- `CODEBERG_TOKEN` (repository secret): an access token of that account with
  the `write:repository` scope, which Git pushes need even when the account
  has no access to the target repository, and `write:issue` to assign the
  pull request.

Without them the job only prints the proposed diff, with a warning. Run
`Propose AUR Update` by hand to retry or preview one release; it defaults to a
dry run, which shows the diff in the job summary. Locally:

```sh
aur/propose-codeberg --dry-run v0.41.0
```

## Pushing to the AUR directly

Once a Gufo maintainer has an AUR account and is a co-maintainer of the
package, CI can push the update itself and the Codeberg step goes away:

- Add the AUR account's SSH key as a secret (`AUR_SSH_PRIVATE_KEY`) and pin
  `aur.archlinux.org`'s host key in the workflow.
- Replace the push in `propose-codeberg` with a clone of
  `ssh://aur@aur.archlinux.org/gufo.git`, the same recipe-comparison and
  release-field steps against that repository (its last commit replaces
  `codeberg-base`), and a commit and push to its `master` branch. The AUR
  accepts only top-level files and requires `.SRCINFO` in every commit.
- Keep the dry run and the version skip, and keep the release pull request
  build unchanged.
