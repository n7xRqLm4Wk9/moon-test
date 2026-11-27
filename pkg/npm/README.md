# mooncode

One command to install [Moon](https://github.com/n7xRqLm4Wk9/moon-test) — the AI terminal IDE for Termux.

```bash
npm install -g mooncode
mooncode
```

Version clock: **+0.0.1 per update**, independent of Moon's git tags —
the launcher always fetches the latest Moon release at run time, so the
package only changes when the launcher itself changes (or this note is
updated). Currently cut against Moon v2.2.0.

This package is a ~15 KB launcher. There is no node app inside: it wraps
`launch.py`, which fetches the latest Moon release from GitHub at run
time and starts it. Your OpenRouter key, sessions and logs live in
`~/.moon` (override with `MOON_HOME`), never in the npm tree — so this
package is published once and never needs to chase Moon's releases.

- State folder: `~/.moon` (override `MOON_HOME`)
- Pinned release: `MOON_TAG=v2.2.0 mooncode`
- Cache-only (offline-safe): `MOON_NO_UPDATE_CHECK=1 mooncode`
- Python 3.8+ required (Moon is pure Python stdlib; Termux: `pkg install python`)

Manual release process (maintainer): bump `"version"` in `package.json`
only to note which Moon release this was cut against — the launcher always
fetches the latest tag regardless. Re-sync `launch.py` from the repo root
whenever it changes.
