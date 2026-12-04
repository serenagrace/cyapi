# CyAPI

[![Cynthia](https://img.shields.io/github/v/release/serenagrace/cynthia?label=Cynthia)](https://github.com/serenagrace/cynthia)
[![Tests](https://github.com/serenagrace/cyapi/actions/workflows/tests.yml/badge.svg)](https://github.com/serenagrace/cyapi/actions/workflows/tests.yml)

Shared HTTP and WebSocket host and status APIs for Cynthia. Optional plugins
register their own endpoints; CyCV exposes SSIM data and its pane when active.

## Installation

Install Cynthia with Python 3.11 and add CyAPI to `plugins.toml`:

```toml
plugins = ["serenagrace/cyapi"]
```

CyAPI 2 requires Cynthia 2.1 or later. Install plugins as the non-root owner
of the virtual environment and restart Cynthia. Set `cyapi.ports` to one or
more localhost listener ports; every port serves the same routes:

```yaml
cyapi:
  ports: [8000]
  # Optional: probe required routes through your reverse proxy at startup.
  # public_url: https://example.com
```

If `cyapi.ports` is absent, the old `web.port` is used, or 8000 if unset.
Old per-plugin ports that conflict with the selected ports stop web route
registration and produce a warning. Review and remove those settings after
choosing the shared ports. No old port is added automatically. Configure your
reverse proxy to allow the routes you want public; HTTPS and access controls
remain its responsibility. A public URL check runs from the Cynthia host and
cannot prove reachability from other networks.

Plugins export FastAPI router factories through their manifest's `web` list.
`cyapi.api.register_json(router, path, value)` registers a read-only JSON
endpoint for a value or a synchronous or asynchronous no-argument callback.
Callbacks run in the web-host process, so use shared state or IPC for values
owned by another process. Route conflicts disable the later plugin's web
routes, not its other functionality. `/api/status` exposes the shared status
snapshot, and `/api/status_fields` exposes producer-declared field descriptions;
do not put secrets in status.

## Discord Rich Presence client

CyClient polls `/api/user_status` and updates the local Discord desktop
application. Run it on the desktop machine with access to the CyAPI host.
Edit `CLIENT_ID`, `CYNTHIA_HOSTNAME`, and `CYNTHIA_PROTOCOL` in
`cyapi/cyclient.py` as needed; the same host is used for video links.

To install the client together with CyAPI from its checkout in a Python 3.11
environment:

```bash
python -m pip install -e ".[client]"
cyclient
```

For a lightweight desktop installation without Cynthia's bot dependencies,
use a CyAPI checkout and run the standalone script directly instead:

```bash
python3 -m venv client-env
client-env/bin/python -m pip install pypresence requests
client-env/bin/python cyapi/cyclient.py
```

The standalone script is not limited to Python 3.11. The server requires
CyAPI, and automatic hunt status is supplied by CyCV when enabled.
To override CyClient's supported fields without changing the viewer, map
consumer fields to shared status fields:

```yaml
cyapi:
  cyclient_fields:
    details: event
    state: status_description
```

CyClient supports `type`, `name`, `details`, and `state` mappings. An absent
shared field leaves the mapped consumer field empty. Set a mapping to `null` to
remove that field. Without mappings, the existing rich-presence shape is used.

## Development

Install the Python 3.11 development dependencies, then run
`env/bin/pre-commit install --install-hooks` to enable formatting checks on
commits and pushes. Activate `env` before running `bin/black.sh` to format the
project.

Licensed under GPL-3.0-or-later; see [LICENSE](LICENSE).
