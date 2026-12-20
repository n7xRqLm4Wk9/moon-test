# mooncode

One command to install [Moon](https://github.com/n7xRqLm4Wk9/moon-test) — the AI terminal IDE for Android (Termux) and Linux.

```bash
npm install -g mooncode
mooncode
```

This package is a ~15 KB launcher. There is no node app inside: it wraps
`launch.py`, which fetches the latest Moon release from GitHub at run
time and starts it. Your provider keys, sessions and logs live in
`~/.moon` (override with `MOON_HOME`), never in the npm tree — so this
launcher can fetch newer Moon releases without reinstalling the npm package.

- State folder: `~/.moon` (override `MOON_HOME`)
- Pinned release: `MOON_TAG=vX.Y.Z mooncode`
- Cache-only (offline-safe): `MOON_NO_UPDATE_CHECK=1 mooncode`
- Python 3.8+ required (Moon is pure Python stdlib; Termux: `pkg install python`)

Maintenance: keep this package's `launch.py` in sync with the repository
root launcher. To publish a package update, set the package version,
check the package contents with `npm pack --dry-run`, and publish it from
`pkg/npm` with an authorized npm account.

History: `mooncode@2.2.3` was re-cut against Moon v2.2.3 by maintainer
decision. Unlike 2.2.2 it carries a real launcher change: every launch now
checks GitHub for a newer release and updates automatically — the old
24h “wait for the window” gate is gone. Fail-soft offline behavior is
unchanged (newest cached release starts). `mooncode@2.3.0` does not
exist on purpose: Moon v2.3.0 changed no launcher code, so
`mooncode@2.2.3` fetches it at run time.

`mooncode@2.4.0` — re-cut by maintainer decision against Moon v2.4.0,
and the first npm package carrying the verifying launcher: the downloaded
release ZIP is checked against the release's `SHA256SUMS` asset BEFORE
extraction (a mismatch, a missing or malformed sums file is a refusal —
the newest already-cached release starts instead), only HTTPS GitHub
hosts are allowed (redirects elsewhere are refused), and ETag caching
makes repeat checks cheap. Moon v2.4.0 is the first sums-carrying
release, so the verifying launcher finally has something it can install.
Fail-soft offline behavior is unchanged. Re-sync: `launch.py` in this
folder is byte-identical to the repo-root `launch.py`.

`mooncode@2.5.0` and `mooncode@2.6.0` are available on npm. The launcher
continues to fetch the current verified GitHub release at run time; the npm
package version and GitHub release version may differ.
