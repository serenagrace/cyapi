# CyAPI

[![Cynthia](https://img.shields.io/github/v/release/serenagrace/cynthia?label=Cynthia)](https://github.com/serenagrace/cynthia)
[![Tests](https://github.com/serenagrace/cyapi/actions/workflows/tests.yml/badge.svg)](https://github.com/serenagrace/cyapi/actions/workflows/tests.yml)

Status APIs for Cynthia's shared web host. Optional plugins register their own
endpoints; CyCV exposes SSIM data and its pane when CyAPI is active.

## Installation

Install Cynthia with Python 3.11 and add CyAPI to `plugins.toml`:

```toml
plugins = ["serenagrace/cyapi"]
```

Shorthand requires Cynthia 2.0.3 or later. Merge entries into your existing
`plugins` array. Older hosts require explicitly named `[[plugins]]`
entries with full GitHub URLs.

Install plugins as the non-root owner of the virtual environment and restart
Cynthia. The host binds localhost only when routes are registered; configure
`web.port` or `web.plugins.cyapi.port` in `config.yaml` to change port 8000.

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

## Development

Install the Python 3.11 development dependencies, then run
`env/bin/pre-commit install --install-hooks` to enable formatting checks on
commits and pushes. Activate `env` before running `bin/black.sh` to format the
project.

Licensed under GPL-3.0-or-later; see [LICENSE](LICENSE).
