# HomeNode

A small, same-origin dashboard for a home network. It brings device discovery, node health, link traffic, Wi‑Fi, activity history, and optional service observations into one browser interface.

[中文说明](README.md) · [Deployment](docs/DEPLOY.md) · [API reference](docs/API.md) · [Privacy boundary](PRIVACY.md)

The screenshots below use Mock data only. They show the layout and interactions, not any real deployment.

![HomeNode overview (Mock)](docs/images/overview.png)

<details>
<summary>Mobile preview (Mock)</summary>

<img src="docs/images/mobile.png" alt="HomeNode mobile Mock preview" width="240">

</details>

## Why it exists

- A practical local dashboard for a home server or small Linux node.
- A responsive desktop and mobile interface without a frontend framework.
- Local-first operation with explicit switches for internet probes, geolocation, and integrations.

## Features

- Device discovery with ARP, online/offline state, manual ping, names, categories, acknowledgement, and record removal.
- CPU, memory, swap, disk, uptime, interface rates, and traffic totals.
- Current Wi‑Fi details and on-demand nearby access-point scanning.
- Activity history with type/device filters and cursor pagination.
- Optional systemd, check-in, PushPlus, PicoClaw, and Xiaomi RA74 observations.
- Loopback-first access, optional management-key sessions, source checks, and limited legacy CORS compatibility.

## Architecture and footprint

```text
Browser ── same-origin HTTP ──> Python standard-library server
                                  ├─ LAN / ICMP / Wi‑Fi collectors
                                  ├─ local JSON and activity logs
                                  └─ optional systemd / curl / router adapters
```

The UI is HTML, CSS, vanilla JavaScript, and SVG. The backend has no pip runtime dependency. The current static build is about 35 KB gzip (`python3 tools/build.py` reports the exact result). That keeps the browser payload small; actual collection still depends on the target Linux tools and permissions.

## Quick start

The demo never scans the real network and keeps its data in memory:

```sh
python3 tools/mock_server.py
```

Open <http://127.0.0.1:8180/>. For a real node, start with [Deployment](docs/DEPLOY.md) and run `python3 tools/build.py` first.

## Security and privacy

The public tree contains no real device inventory, logs, accounts, subscriptions, tokens, keys, screenshots, or deployment history. Keep runtime state in `state/` or an external directory. Store the management key outside the source tree. Internet probes and IP geolocation are off by default. See [PRIVACY.md](PRIVACY.md).

## Development and release checks

```sh
python3 tools/build.py
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 tools/privacy_check.py
python3 tools/package.py
```

`package.py` creates `release/homenode-source.zip` from a fixed allowlist and excludes runtime data and test output. Browser tests require optional `playwright-core` and a local Chrome/Chromium; see [Testing](docs/TESTING.md).

## License

HomeNode 0.1.0 is released under the Apache License 2.0. See [LICENSE](LICENSE).
