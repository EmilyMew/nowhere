# Nowhere Personal Runtime — prototype

One world, multiple runtimes. This branch adds a one-command transport-neutral
runner; the original stdio MCP, authenticated remote MCP and playground remain.
Existing package dependencies and console scripts are unchanged. No MCP server
is started by the personal runner. FastMCP is imported lazily only for MCP.

## Run locally after installing the core dependencies

Use Python 3.11+ with the existing world dependencies (see pyproject.toml).
For a minimal runtime use httpx, numpy, scipy, skyfield, timezonefinder,
opencc-python-reimplemented, ephem, tzdata. Optional observer and poster features
retain their original dependencies and capabilities. A verified CPython 3.13
Linux wheelhouse is a separate release artifact, not assumed installed.

Create request.json:
```json
{"schema":"nowhere-personal-command-v1","command":"open_door","args":{"to":"北京"}}
```
```sh
python -m nowhere.personal.runner --request request.json --checkpoint-out cp-1.zip
```
Use the exact SHA-256 returned in the JSON result and a new request with command
walk and args direction N, distance_km 1:
```sh
python -m nowhere.personal.runner --request request2.json --checkpoint-in cp-1.zip --checkpoint-sha256 SHA256 --checkpoint-out cp-2.zip
```
Each command starts in a fresh process and uses the same registered operation
functions as MCP. A failed process does not publish a candidate archive.
An engine-level domain error may be a normal returned result: the host should
inspect it before committing. The host must never treat a candidate as committed
until actual durable upload and verification succeed. No automatic Library
write or HEAD compare-and-swap is implemented here.

## State inventory
- Durable native state: snapshot the complete isolated NOWHERE_HOME, including
  journey.json, journeys/index and saves, notebook, marks, place memory,
  footprints, traveler data, logs and postcard images. Set NOWHERE_HOME and
  NOWHERE_POSTER_DIR before importing any engine module.
- Personal-only behavioral continuity: the engine RNG, recent salience kinds,
  mishap pacing, postcard and hint counters, co-traveler encounter/meeting
  maps, full lists otherwise truncated by native to_dict(), force_new_slug.
  This sidecar is bound to the native active-save digest. It does not change
  native save_version=1. Do not implicitly call continue_journey on restore:
  that resets physical state and advances the explicit in-world return path.
- Reconstructible: terrain/content indexes, timezone finder, file caches,
  HTTP client/cache/circuit state. No process or lock serialization.
- Transport-only: web URL/port, MCP server, process locks. Not persisted.
- Remaining audit: additional module-level behavioral state, poster image
  path portability, switching journeys and read-only operations. Native save
  imports/exports between runtimes must be tested before declaring parity.

## Acceptance status
This is an initial code change, not an iOS-ready release. Full engine execution,
cold-start time, dependency closure, original MCP protocol parity, host-mediated
observations and Library commit/concurrency are still release gates. Prefer
immutable uniquely named checkpoints with parent SHA-256, read-back verification
and serialized commits. A Library HEAD update is not proven atomic; do not
claim multi-session ACID safety.
