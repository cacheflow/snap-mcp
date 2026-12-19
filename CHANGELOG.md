# Changelog

## [0.2.0](https://github.com/cacheflow/snap-mcp/compare/v0.1.0...v0.2.0) (2026-12-19)


### Features

* **api:** add /terms page and wire security hardening ([2a9e56d](https://github.com/cacheflow/snap-mcp/commit/2a9e56d56e252213919be080411eab3cb4c3b3d0))
* **api:** add /terms page and wire security hardening ([108c9ae](https://github.com/cacheflow/snap-mcp/commit/108c9aeada7b08f867bee63cf236ada34d656f7c))
* **images:** add snap and favicon ([6a7bff8](https://github.com/cacheflow/snap-mcp/commit/6a7bff8f157b826117884f28efb1d0d96d234c97))
* **images:** add snap and favicon ([298722e](https://github.com/cacheflow/snap-mcp/commit/298722e794a9c1b16c8993ce334c69807b208af4))
* **Queries:** Segment store type queries: conveince, rmp and grocery stores ([1c824dc](https://github.com/cacheflow/snap-mcp/commit/1c824dcc57e8b3302e4805b267184abae434d3fb))
* **Queries:** Use ArcGIS for queries except list_rmp_counties ([1afb1db](https://github.com/cacheflow/snap-mcp/commit/1afb1db11105a9620dc7a8540d9c8ac366ec7876))
* **Queries:** Use ArcGIS for queries except list_rmp_counties ([5ad4cfa](https://github.com/cacheflow/snap-mcp/commit/5ad4cfa1812ab07a33ee6cad9098d437b7adecff))
* **State & County:** Add county and state listing ([5fdb052](https://github.com/cacheflow/snap-mcp/commit/5fdb052e375de33106e235905f7e27bb94375784))
* **State & County:** Add county and state listing ([c8d2d18](https://github.com/cacheflow/snap-mcp/commit/c8d2d1895421345012c58d2bd53a98fde67881ec))
* **Stores & CI:** Segment store type queries and add release process ([2463bdf](https://github.com/cacheflow/snap-mcp/commit/2463bdf18ff45cc9dfcbd6523dc460d942ed080e))


### Bug Fixes

* **Queries:** Fix rmp, convenience and grocery store queries and unable to find store record by id in get_store ([8a6ba0d](https://github.com/cacheflow/snap-mcp/commit/8a6ba0d24290a1819edea92842f4b3b8dd5d5f21))


### Performance Improvements

* **database:** Use QueuePool over NullPool to fix double TLS/auth handshakes ([b098109](https://github.com/cacheflow/snap-mcp/commit/b0981095a45035b7ddcdc014d4e521eb7d6ae0fa))
* **database:** Use QueuePool over NullPool to fix TLS/auth handshake being reinitialized on every request ([31b3c56](https://github.com/cacheflow/snap-mcp/commit/31b3c56f0fddf3c0232d1f0ded4122e3a89027e3))
