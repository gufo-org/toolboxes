# Quadlet Service for the Gufo Server

Quadlet is Podman's systemd generator: it reads `.container` files and turns
them into user services. [`quadlet/gufo.container`](../quadlet/gufo.container)
is a verified example that serves one text model rootless from the
`gufo-runtime` image. Quadlet needs Podman; for Docker, use the hand-written
unit described in [systemd.md](systemd.md) instead.

Start with the [quick start](quickstart.md) for image tags and GPU
permissions, and [host configuration](host-configuration.md) for kernel,
groups and locked-memory limits.

## Requirements

- Quadlet, shipped with Podman since 4.4; the example here is verified on
  Podman 5.8 with `crun` as the OCI runtime (`keep-groups` needs it).
- Rootless Podman, with the device-group setup from the
  [quick start](quickstart.md).
- A persistent systemd user session: `loginctl enable-linger $USER`.

## 1. Create the host directories

```sh
mkdir -p ~/.config/containers/systemd
mkdir -p ~/.local/share/gufo/models
install -d -m 0700 ~/.local/state/gufo
```

The example splits model storage from the engine's working state on purpose,
following the XDG base directory specification:

| Host path | Container path | Role |
| :--- | :--- | :--- |
| `~/.local/share/gufo` | `/home/gufo/.local/share/gufo` (`rw`) | `$XDG_DATA_HOME`: models, extension modules and the server list, shared with an installed gufo |
| `~/.local/state/gufo` | `/var/cache/gufo` (`rw`) | `$XDG_STATE_HOME` on the host, cache root in the container |

Both continuation snapshots and the GGUF digest cache live under that second
path, because both are expensive to rebuild: dropping the snapshots costs a
re-prefill, dropping the digest cache costs a hash pass over every shard. That
is why the host side is the state root and not `~/.cache`, which cleanup tools
and muscle memory treat as disposable. Keeping the root `0700` is also why it
is not world-readable. `--cache-disk` creates its own subdirectory, so the only
manual step is the parent directory the bind mount needs.

The two container paths are fixed by the engine rather than chosen here: it
derives every cache path from `$XDG_CACHE_HOME` plus its own `gufo/` component,
so with `XDG_CACHE_HOME=/var/cache` the mount at `/var/cache/gufo` holds
`continuation/` and `gguf-sha256-v1/` as siblings, and
`--cache-disk /var/cache/gufo/continuation` names the directory the engine
would have derived itself.

Copy model files in as before. The loader discovers sibling shards, so naming
the first shard (`…-00001-of-00004.gguf`) is enough. Hugging Face symlink
layouts have the same constraint as in the [quick start](quickstart.md): mount
the repository root, not an individual snapshot directory.

If `~/.local/share/gufo/models` is itself a link to another disk, mount the link's
target at the same path too, or the link points nowhere in the container:
`Volume=/srv/models:/srv/models:ro`.

Extension modules work only with the Gufo build they were built for. If you also
use an installed Gufo, run `gufo extension update` in both after installing or
updating an extension in one of them.

The `:z` on the data mount relabels that tree so the container can read it. It
is safe here because the directory belongs to Gufo, but if several engines
share one large weight tree, mount that tree as well — for example
`Volume=%h/models:/models:ro` — and prefer `PodmanArgs=--security-opt=label=disable` over `:z`,
which would relabel the shared tree every start.

## 2. Install the unit

```sh
cp quadlet/gufo.container ~/.config/containers/systemd/
systemctl --user daemon-reload
```

Install under `$XDG_CONFIG_HOME/containers/systemd`, not
`$XDG_RUNTIME_DIR/containers/systemd`. Quadlet scans both, but the runtime
directory is tmpfs: the source file and the service disappear on reboot.

The `[Install]` section is applied by the generator itself, so
`systemctl --user enable` is not needed and does not persist. Confirm the
generator claimed the file and wired it into `default.target`:

```sh
systemctl --user show gufo.service -p SourcePath -p UnitFileState
readlink -f /run/user/$(id -u)/systemd/generator/default.target.wants/gufo.service
```

If the earlier hand-written unit is still around, stop it *before* deleting it.
Removing the file and reloading does not stop the running service: systemd
keeps a unit whose file vanished running as `not-found`, so it still holds port
8080 and the Quadlet unit fails to publish. `disable --now` stops it and drops
the wants symlink, so the manual symlink removal is not needed:

```sh
systemctl --user disable --now gufo-serve.service
rm -f ~/.config/systemd/user/gufo-serve.service
systemctl --user daemon-reload
```

The two units have different names (`gufo.service` here, `gufo-serve.service`
for the Docker path), so both can be installed without any warning until one of
them fails to bind. `systemctl --user list-units --all | grep gufo` is the check.

## 3. Start and verify

```sh
systemctl --user start gufo
journalctl --user -u gufo -f
```

`Notify=healthy` postpones systemd's readiness notification until the `/ready`
probe passes, so `systemctl --user start gufo` blocks through model loading and
`systemctl --user is-active gufo` reports `activating` until the backend can
actually serve. Loading the 111 GB Flash-Next shards measured 61 s on the
verification host with the shards already read once, and about 100 s with a cold
page cache. Probe directly too —
that is the check to script:

```sh
curl -fsS http://127.0.0.1:8080/health   # 503 with a load stage until ready
curl -fsS http://127.0.0.1:8080/ready    # 503 until a backend is loaded
curl -fsS http://127.0.0.1:8080/v1/models
```

While the model loads, the port is already open and every route — `/health`
included — answers `503` with `Retry-After: 1` and a `progress`/`message` pair
naming the load stage, so a supervisor that only accepts `200` keeps waiting
instead of seeing a connection refusal. `/healthz` and `GET /` alias the
liveness route, `/readyz` the readiness one.

The engine has no authentication: there is no `--api-key` to set (it was
removed in 0.29 and now fails as an unknown argument). The unit therefore
publishes on loopback only. When other machines need the server, put a reverse
proxy in front and let it own TLS, auth and the stable address, rather than
publishing this port on the LAN.

## 4. Adapt the command

The example runs the Qwen3.8 Flash-Next shard set with the disk tier enabled.
Flags worth reviewing before reuse:

| Option | Default | Notes |
| :--- | :--- | :--- |
| `--model` | required | First shard of a split file; siblings are discovered. |
| `--mmproj` | discovered beside the model | Vision sidecar. |
| `--speculative` | off (AR, one token per step) | `mtp` is the Flash-Next draft mode and needs `--mtp-model`; the MTP sidecar is *not* discovered beside the model the way `--mmproj` is. |
| `--served-model-name` | the artifact's display name | Repeatable: the first id is primary and the rest are aliases. The default can contain spaces — `/v1/models` here reports `Qwen3.8 Flash Next` — so set this when clients expect a slug. |
| `--sessions` | `1` | Requests above one session serialize. Each session reserves context capacity and shrinks the RAM snapshot budget. |
| `--context` | model native | Raises per-session memory and shrinks the RAM snapshot budget (`MemAvailable / 2`, sampled after loading). |
| `--cache-disk` | off | Adds the restart-safe tier. The directory is a required argument. |
| `--cache-disk-bytes` | 8 GiB | Retention for that tier; the example host keeps 32 GiB. |
| `--cache-disk-staging-bytes` | 8 MiB for Flash-Next | A pinned disk *transfer buffer*, not a checkpoint-size limit — older guides pass tens of GiB here, which now pins that much unified memory. |
| `--cache-ram-bytes` | auto: half free RAM, at most 32 GiB | `off` keeps no RAM checkpoints; sessions still reuse their own live state. |
| `--max-pending` | `16` | Queued requests; `0` rejects while every session is busy. |
| `--max-pending-per-client` | `--max-pending` | Per-client share of that queue. |
| `--stall-timeout-ms` | `0` (off) | At least 60000. A generation that makes no progress this long is treated as device loss and exits 75. |
| `--request-timeout-ms` | `0` (off) | Queue plus generation budget per request. |

`Network=pasta:--ipv4-only` is what rootless Podman uses by default since 5.0,
made explicit and restricted to IPv4. `Network=host` skips the userspace hop if
throughput matters more than isolation, but it also skips loopback-only
publishing, so pair it with a firewall or a proxy.

## 5. Readiness, liveness and auto-updates

### Readiness

The example probes `/ready` with `curl`, which the runtime image provides.
`-m 10` bounds the request itself, and `HealthTimeout=15s` sits behind curl so
that a slow probe is always reported as curl's exit code rather than as a
healthcheck timeout killing it. `Notify=healthy` then turns that probe into
systemd's startup signal, and the pairing is what makes the rest of this
section work:

- `systemctl --user start gufo` blocks until the model serves, and units that
  order after it wait for the same moment.
- a build that never passes `/ready` becomes a **failed start job** at
  `TimeoutStartSec`. That failure is the only signal `podman auto-update` has
  for deciding that a new image is bad.
- both halves are required. `Notify=healthy` with `TimeoutStartSec=infinity`
  makes "READY never arrived" indistinguishable from "still loading".

`HealthStartPeriod=300s` is not a load estimate, it is the line between
"loading" and "wedged". While it runs, a failing probe is recorded but does not
count against `HealthRetries`, so a slow load is never stopped mid-load. Set it
above the slowest load you are willing to accept — a load slower than this is
stopped and retried, which is exactly what a bad image looks like. Once it
expires, `HealthRetries` failures at `HealthInterval` (90 s) declare the
container unhealthy.

That grace does not stop at READY. On Podman 5.8 a failing probe inside the
start period leaves the failing streak at zero even after the server has been
healthy, so a wedge that lands in the window is not acted on until the period
ends. The value is therefore also the unmonitored window after every start:
raise it to cover a slower load, and accept that a wedge in that window waits
for the period to run out.

### Liveness

`READY` is one-shot. A later `healthy → unhealthy` transition sends systemd
nothing, so without `HealthOnFailure=` a wedged server keeps its listener open,
answers nothing, and stays `active (running)` forever. The example sets
`HealthOnFailure=stop`, which stops the container on the transition and lets
`Restart=always` start a fresh one.

Prefer `stop` over `kill`: `stop` follows `StopSignal=SIGTERM` and therefore the
cancel-and-drain path in [section 6](#6-stop-and-restart-behaviour), while
`kill` skips it. A process wedged badly enough to ignore `SIGTERM` is SIGKILLed
after `StopTimeout` either way, so the gentle path costs at most that much.
A real wedge is therefore detected after three failed probes — each one bounded
by `-m 10` and spaced by `HealthInterval`, so about two minutes, measured at
130 s — once the start period has expired. Then it is stopped, SIGKILLed after
`StopTimeout`, and reloaded: budget about five minutes to a recovered server,
longer if the wedge lands inside the start period.
Recovery is cheaper in prompt terms than that, because `--cache-disk` rebuilds
conversations from snapshots instead of re-prefilling them.

Two failures the engine now detects itself need no probe: a lost GPU context or
`--stall-timeout-ms` with no progress exits `75`, which `Restart=always`
restarts and the journal records as `device_lost`. The health probe covers what
those cannot see — a process that is alive, listening, and answering nothing.

Because recovery and a human tuning the unit both restart the service, and each
attempt costs a full load, `[Unit]` sets the start-rate limit explicitly. The
systemd default (5 starts in 10 s) cannot fire when each attempt runs for
minutes, and simply raising the burst does not fix that either: the limit counts
attempts inside `StartLimitIntervalSec`, so the window has to contain the
attempts it counts or the counter slides forward and never trips.

```
StartLimitIntervalSec > StartLimitBurst * (TimeoutStartSec + TimeoutStopSec + RestartSec)
```

With the numbers here that is `3 * (1800 + 180 + 10) = 5970 s`, and the unit
sets 7200. Failures that happen fast — a missing weight file, an unreadable
mount, a bad flag — burn the same three attempts in seconds rather than minutes.

When the limit trips, the service stays in `failed` with "Start request repeated
too quickly". `systemctl --user reset-failed gufo.service` is not optional
politeness: the attempts stay counted for the whole interval, so restarting
without it is refused immediately even after the cause is fixed, while
`reset-failed` clears the counter. That also means the window is long: with
7200 s here, three failures in the last two hours are enough to latch.

### Auto-updates

The unit ships with `AutoUpdate=registry` and a floating `:latest` image, so the
stock Podman timer drives updates:

```sh
systemctl --user enable --now podman-auto-update.timer
systemctl --user list-timers podman-auto-update.timer
podman auto-update --dry-run --format '{{.Image}} {{.Updated}} {{.Unit}}'
```

The stock user timer is `OnCalendar=daily` with a 15-minute random delay, so the
cutover lands at an unpredictable time, restarts a warm server, and can promote
an untested engine build. If that is not acceptable, there are three knobs:

- **Gate it.** Keep `AutoUpdate=registry`, which is what declares the policy,
  but drive the update yourself:

  ```sh
  systemctl --user disable --now podman-auto-update.timer
  podman auto-update --dry-run --format '{{.Image}} {{.Updated}} {{.Unit}}'
  systemctl --user start podman-auto-update.service
  ```

- **Narrow the range.** The policy resolves the tag recorded on the container, so
  the tag has to float. `:latest` takes every release; the minor tags in the
  image repository float over patches only. List them with
  `skopeo list-tags docker://ghcr.io/gufo-org/toolboxes/gufo-runtime`.
- **Move the window.** Override the timer with a quiet-hour `OnCalendar=`.

Pinning is not a fourth knob — it disables the policy. `AutoUpdate=registry`
compares the remote digest **of a tag**, so a digest reference or a `sha-*` tag
resolves to itself forever and nothing updates, quietly. Pin that way only when
no updates at all is the intent.

Rolling back is cheap, because the published patch tags are retained:

```sh
podman pull ghcr.io/gufo-org/toolboxes/gufo-runtime:0.39.0  # last known good
# set Image=ghcr.io/gufo-org/toolboxes/gufo-runtime:0.39.0, then
systemctl --user daemon-reload && systemctl --user restart gufo
```

A named tag also survives `podman image prune`; the dangling image that the old
`latest` used to point at does not, so do not prune between an update and the
rollback you may want. Podman's own `--rollback` is best effort: it judges the
restart by the READY it receives over sdnotify — another reason for
`Notify=healthy` — and `Restart=always` relaunches every `RestartSec`, which can
race that check. Watch the first restart after any update.

## 6. Stop and restart behaviour

`gufo serve` handles `SIGTERM` and `SIGINT`, and the unit keeps Podman's default
`StopSignal=SIGTERM`. On stop it:

1. closes the listener, so new connections are refused;
2. shuts down every accepted socket, which the generation loop reads as a client
   disconnect and uses to cancel that request;
3. waits for in-flight requests to unwind;
4. drains accepted disk-cache writes while backend objects destruct;
5. exits with status 0.

This is cancellation, not connection draining: there is no mode that finishes
in-flight requests while refusing new ones, so clients see truncated or reset
responses and should retry. Consequences for the unit:

- `StopTimeout` (Podman's `--stop-timeout`) bounds the drain, and systemd's
  `TimeoutStopSec` must be larger, otherwise systemd cuts the stop job short.
  Some distributions also escalate an over-run stop to `SIGABRT` with a core
  dump instead of a quiet `SIGKILL`.
- A second `SIGTERM` during a stuck request does not force an exit; only the
  `SIGKILL` after `StopTimeout` does.
- Signal handlers are installed after the model loads. A stop during loading
  exits immediately with the default action and logs nothing, which is why the
  port answering `503` is the only evidence that a loading server is alive.
- Because shutdown exits 0, `Restart=always` restarts crashes, the `device_lost`
  exit status 75, and SIGKILLs, but never a deliberate
  `systemctl --user stop`.
- Video jobs do not survive a restart. Queued and running jobs are cancelled on
  stop, and the next start recovers only jobs recorded as completed, deleting the
  rest of their storage; re-submit them.

## Troubleshooting

- `crun` missing or `--group-add keep-groups` unsupported: check
  `podman info --format '{{.Host.OCIRuntime.Name}}'`.
- ROCm finds no device, or reports a misleading `Memory critical` while GPU
  enumeration succeeds: on SELinux hosts the container may be denied `map` on
  `/dev/kfd`. Check the host audit log, then allow device mapping if the policy
  scope is acceptable — it applies to every container on the host:

  ```sh
  sudo ausearch -m avc -ts recent | grep -E '/dev/kfd|hsa_device_t'
  sudo setsebool -P container_use_devices true
  ```
- `Failed to open GGUF … Permission denied` on an SELinux host: the data mount
  has no label access. Use `:z` for a directory Gufo owns, or
  `PodmanArgs=--security-opt=label=disable` for a shared weight tree you do not
  want relabelled. `ls -dZ <dir>` reports `container_file_t` once the relabel
  has happened.
- `event=load_phase phase=artifact_identity` for a long time: the first launch
  hashes every shard. Keeping the state directory on a persistent volume, as the
  example does, makes later launches reuse that digest.
- Container marked unhealthy during startup: `HealthStartPeriod` is shorter
  than the model load, so the load is stopped and retried until the start-rate
  limit latches. Raise the period, then `reset-failed`.
- A wedged server stays `active (running)` after a restart: the wedge landed
  inside `HealthStartPeriod`, where failures are recorded but not acted on.
- `activating` for a long time and then a failed start at `TimeoutStartSec`: the
  readiness gate working, not a new failure mode — `/ready` never passed. Read
  the load log, and pre-pull the image if the start also included a slow pull.
- "Start request repeated too quickly": the `[Unit]` start-rate limit. Fix the
  cause, then `systemctl --user reset-failed gufo.service`.
- `unexpected argument '--api-key'`: the engine no longer has authentication.
  Remove the flag and keep the server on loopback.
- Permission denied on a bind mount: the runtime writes as UID/GID `1000:1000`.
  On SELinux hosts, `:z` relabels the whole host tree for shared access and
  `:Z` gives it a private label; after the first start
  `ls -dZ ~/.local/state/gufo` reports `container_file_t`.
