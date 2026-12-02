# CyAPI

Status APIs for Cynthia's shared web host. Optional plugins register their own
endpoints; CyCV exposes SSIM data and its pane when CyAPI is active. Install a
Cynthia build with the shared plugin web host, then configure:

```toml
[[plugins]]
name = "cyapi"
repository = "https://github.com/serenagrace/cyapi.git"
```

Install plugins as the non-root owner of the virtual environment and restart
Cynthia. The host binds localhost only when routes are registered; configure
`web.port` or `web.plugins.cyapi.port` in `config.yaml` to change port 8000.

Python 3.11 is required. For development, install `.[dev]`, run
`pre-commit install`, and run `python -m pytest`.

Licensed under GPL-3.0-or-later; see [LICENSE](LICENSE).
