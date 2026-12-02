# Changelog

## Second iteration

- Expanded provisional Python compatibility; course checks remain separate from the runsc boundary.
- Bounded guest lifetimes and concurrency; synthetic mixed workloads and opt-in host checks.
- Independent scheduler/publisher and evaluation roles, with match-batch recovery.
- Ed25519 signed publication and offline verification; per-game scores, baseline settings and rules version.

## Initial release

- Private team enrollment, versioned submissions, restore, participation and deletion.
- Deterministic league, runsc execution, daily frozen manifests and resumable seed jobs.
- Separate Cloudflare Worker and D1 mirror with a Beijing-time release embargo.
- CLI, public scoreboard, trusted-host console, automated tests and operator guides.
