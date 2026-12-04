# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.3.x   | Yes       |

## Reporting a Vulnerability

If you discover a security vulnerability, please report it responsibly:

1. **Do not** open a public GitHub issue
2. Email **jsdardashti@gmail.com** with:
   - Description of the vulnerability
   - Steps to reproduce
   - Potential impact assessment

This is a maintainer-run project; reports are typically acknowledged within a week.

## Map Keys (Cesium ion, Google)

The launcher seals these keys with DPAPI in files only your Windows account may open, hands them to the one server it starts on standard input (`-UseMapKeys`), and gives the page it opens a secret made for that run, after the `#` of the address. `GET /api/config` answers with a key only to a same-machine request that carries the secret, and the page asks only after a real click. What this does not protect against:

- **Other programs running as you.** They can decrypt the files, read the memory of the server or the browser, and read the address the browser was started with, secret included, from its command line for as long as the run lasts.
- **The page itself.** Once turned on, the key is in the browser: an extension with access to the page, the console, or the Cesium script from its CDN can read it. The secret sits in the tab's session storage, which the browser keeps in its profile.
- **The services.** Cesium and Google see the key with every request, and `-SetKeys` checks a new ion token by sending it to api.cesium.com in the address.
- **A key that was already exposed.** A user variable an older launcher saved was visible to every process started since. `-MoveKeys` seals it; only replacing it at the provider makes the old one worthless.

Restrict the key at the provider (allowed addresses, allowed APIs, a quota): that holds wherever it ends up.

## Safety-Critical Components

This project contains safety-critical code paths where bugs could lead to incorrect risk assessments:

| Component | File | Concern |
|-----------|------|---------|
| Risk classification | `src/sda/conjunction.py` | Incorrect threat levels could cause missed collision warnings |
| Collision probability | `src/sda/probability.py` | Numerical errors could under/overestimate Pc |
| SGP4 propagation | `src/sda/propagator.py` | Wrong coordinate frame or gravity model produces invalid orbits |
| Maneuver planning | `src/sda/maneuver.py` | Incorrect delta-V could worsen conjunction geometry |

Changes to these components undergo mandatory safety review before merge.

## Scope

This tool is for **research and educational purposes**. It should not be used as a sole source of truth for operational satellite collision avoidance decisions.
