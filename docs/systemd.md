# Systemd Integration for Gufo Server

You can run `gufo serve` as a background systemd user service via Podman.

For rootless Podman, prefer the [Quadlet service](quadlet.md), which the
`quadlet/` directory ships as a maintained example. This page documents a
hand-written unit; that form is also the only option for Docker.

---

## 1. Directory Setup

Create the data folder on your host. The unit mounts all of `~/.local/share/gufo`,
so the container uses the same models and extension modules as an installed Gufo:

```bash
mkdir -p ~/.local/share/gufo/models
```

Place your model GGUF file inside:
```bash
cp /path/to/my-model.gguf ~/.local/share/gufo/models/model.gguf
```

If `~/.local/share/gufo/models` is itself a link to another disk, mount the link's
target at the same path too, or the link points nowhere in the container:
`-v /srv/models:/srv/models:ro`.

---

## 2. Installing the Service

Copy the systemd service file into your user services directory:

```bash
mkdir -p ~/.config/systemd/user/
cp systemd/gufo-serve.service ~/.config/systemd/user/
```

Reload the systemd user daemon:
```bash
systemctl --user daemon-reload
```

---

## 3. Managing the Service

```bash
# Start the server
systemctl --user start gufo-serve

# Enable on boot (persistent login session)
systemctl --user enable gufo-serve
loginctl enable-linger $USER

# Check status and logs
systemctl --user status gufo-serve
journalctl --user -u gufo-serve -f

# Stop the server
systemctl --user stop gufo-serve
```

The server will be reachable on `http://127.0.0.1:8080`.
