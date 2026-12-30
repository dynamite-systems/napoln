# Changelog

## [0.2.17](https://github.com/dynamite-systems/napoln/compare/v0.2.16...v0.2.17) (2026-12-30)


### Bug Fixes

* list available skills in "skill not found" error instead of invalid `napoln list <source>` hint (AI agent) ([#150](https://github.com/dynamite-systems/napoln/issues/150)) ([93f363d](https://github.com/dynamite-systems/napoln/commit/93f363d435815086818220e900858f135b494da5)), closes [#120](https://github.com/dynamite-systems/napoln/issues/120)

## [0.2.16](https://github.com/dynamite-systems/napoln/compare/v0.2.15...v0.2.16) (2026-12-25)


### Features

* turn installed skills off and on ([#147](https://github.com/dynamite-systems/napoln/issues/147)) ([41e6a9b](https://github.com/dynamite-systems/napoln/commit/41e6a9bead1d41a14280977d15f422a11dedbc85)), closes [#146](https://github.com/dynamite-systems/napoln/issues/146)

## [0.2.15](https://github.com/dynamite-systems/napoln/compare/v0.2.14...v0.2.15) (2026-12-06)


### Bug Fixes

* limit manifest local sources to the project and store placements relative to it ([#144](https://github.com/dynamite-systems/napoln/issues/144)) ([969b9dd](https://github.com/dynamite-systems/napoln/commit/969b9dd64cd541dec5d8df89fefbafbbca5660a9))

## [0.2.14](https://github.com/dynamite-systems/napoln/compare/v0.2.13...v0.2.14) (2026-12-06)


### Bug Fixes

* replace broad except Exception with specific exception types ([#105](https://github.com/dynamite-systems/napoln/issues/105)) ([5a07df4](https://github.com/dynamite-systems/napoln/commit/5a07df471bab2b9596739431a3848f169d8d4370)), closes [#46](https://github.com/dynamite-systems/napoln/issues/46)
* validate skill-provided versions and names before using them in paths ([#143](https://github.com/dynamite-systems/napoln/issues/143)) ([09d01cc](https://github.com/dynamite-systems/napoln/commit/09d01cc442c009f3a4f63503129903a9c373c475))

## [0.2.13](https://github.com/dynamite-systems/napoln/compare/v0.2.12...v0.2.13) (2026-12-06)


### Bug Fixes

* **add:** don't print dry-run apply hints after an install error ([#127](https://github.com/dynamite-systems/napoln/issues/127)) ([aac470e](https://github.com/dynamite-systems/napoln/commit/aac470ee90c6264446a4b6add3e3825fecd7d73f))
* fall back to default branch when latest tag has no skills ([#137](https://github.com/dynamite-systems/napoln/issues/137)) ([8347db0](https://github.com/dynamite-systems/napoln/commit/8347db0e0b65399605802945bc6c197d92abb789))
* handle skills that move within their upstream repo ([#129](https://github.com/dynamite-systems/napoln/issues/129)) ([66d98ec](https://github.com/dynamite-systems/napoln/commit/66d98ec0649ed863b2504d4b9379be912d9be0f1))
* keep branch-pinned skills on their branch during upgrade ([#138](https://github.com/dynamite-systems/napoln/issues/138)) ([7b2406b](https://github.com/dynamite-systems/napoln/commit/7b2406b7d0fd3466a5b723ba1de3095424977264))
* skip non-Markdown files that already match upstream during merge ([#134](https://github.com/dynamite-systems/napoln/issues/134)) ([8ce4399](https://github.com/dynamite-systems/napoln/commit/8ce4399c4ef71a443ab8f8801a1b259a544d020e))
* sync runtime version and uv.lock with release metadata ([#128](https://github.com/dynamite-systems/napoln/issues/128)) ([74e0f5f](https://github.com/dynamite-systems/napoln/commit/74e0f5f2fd4258be0cd5af878290156e9dcd9443))


### Documentation

* make placement directory the canonical skill identity ([#130](https://github.com/dynamite-systems/napoln/issues/130)) ([645cfca](https://github.com/dynamite-systems/napoln/commit/645cfcad48cdbd02d2e47ee95e7fbe5370fa3985))
* split README introduction into two paragraphs ([#123](https://github.com/dynamite-systems/napoln/issues/123)) ([945e5fb](https://github.com/dynamite-systems/napoln/commit/945e5fbc7b48a7957a70604919e29681f32b2f75))

## [0.2.12](https://github.com/raiderrobert/napoln/compare/v0.2.11...v0.2.12) (2026-09-22)


### Features

* scope --all, --skill, and picker to a repo subdirectory ([#116](https://github.com/raiderrobert/napoln/issues/116)) ([9ec54c4](https://github.com/raiderrobert/napoln/commit/9ec54c430662f42169c6743bf3a28dd79d2563e1)), closes [#115](https://github.com/raiderrobert/napoln/issues/115)

## [0.2.11](https://github.com/raiderrobert/napoln/compare/v0.2.10...v0.2.11) (2026-04-25)


### Features

* add napoln enable command ([#72](https://github.com/raiderrobert/napoln/issues/72)) ([ba6e611](https://github.com/raiderrobert/napoln/commit/ba6e6111bee07f12f1de9dbbf617a46d72f7251c))


### Documentation

* add implementation plan for napoln enable command ([d91a851](https://github.com/raiderrobert/napoln/commit/d91a8516cb55121b64ef8bc85956ef2eabdfdc3b))
* add spec for napoln enable command ([b9f5da2](https://github.com/raiderrobert/napoln/commit/b9f5da22fdbcbea5e7cafd429ac5e421e5af05d0))

## [0.2.10](https://github.com/raiderrobert/napoln/compare/v0.2.9...v0.2.10) (2026-04-25)


### Features

* add Hermes agent support ([e8745e1](https://github.com/raiderrobert/napoln/commit/e8745e19a29c7135014d4dc7e93798ea46079dc3))


### Bug Fixes

* write manifest atomically via temp + rename ([#63](https://github.com/raiderrobert/napoln/issues/63)) ([7751e0f](https://github.com/raiderrobert/napoln/commit/7751e0fa796353b9833f74ae152419055caffdd1)), closes [#20](https://github.com/raiderrobert/napoln/issues/20)


### Performance Improvements

* scope and throttle git fetches in resolve_git ([#66](https://github.com/raiderrobert/napoln/issues/66)) ([6c4d0da](https://github.com/raiderrobert/napoln/commit/6c4d0daee3afa975252c57b988de13a7c7684bbe)), closes [#25](https://github.com/raiderrobert/napoln/issues/25)

## [0.2.9](https://github.com/raiderrobert/napoln/compare/v0.2.8...v0.2.9) (2026-04-22)


### Documentation

* clarify one SKILL.md serves every agent ([#41](https://github.com/raiderrobert/napoln/issues/41)) ([9e130aa](https://github.com/raiderrobert/napoln/commit/9e130aa41cea29b802b5916949868b8f4f81de00)), closes [#10](https://github.com/raiderrobert/napoln/issues/10)

## [0.2.8](https://github.com/raiderrobert/napoln/compare/v0.2.7...v0.2.8) (2026-04-22)


### Bug Fixes

* **install:** re-fetch skills when store is empty ([#39](https://github.com/raiderrobert/napoln/issues/39)) ([4e0a959](https://github.com/raiderrobert/napoln/commit/4e0a959f1dd5dc203ad05696fdefcd95feb633f4))

## [0.2.7](https://github.com/raiderrobert/napoln/compare/v0.2.6...v0.2.7) (2026-04-17)


### Features

* **remove:** accept multiple names and --from-source ([#31](https://github.com/raiderrobert/napoln/issues/31)) ([e075639](https://github.com/raiderrobert/napoln/commit/e075639b4e04cb14a6674ab503ae70d190fc13ef))

## [0.2.6](https://github.com/raiderrobert/napoln/compare/v0.2.5...v0.2.6) (2026-04-16)


### Documentation

* add asciinema demo to README ([94876fa](https://github.com/raiderrobert/napoln/commit/94876fa2ec25f5c043d00b24f37c743418cc56bf))
* add GIF demo of agent installing skills ([7c3d6cb](https://github.com/raiderrobert/napoln/commit/7c3d6cbde2857353fe5a7ce647cc2fddbd348ab8))
* move demo GIF to top of README ([33eb773](https://github.com/raiderrobert/napoln/commit/33eb773d0d1aa21392ee1b0efd0ec578901a5217))
* restructure README like uv ([8adc744](https://github.com/raiderrobert/napoln/commit/8adc7449a6bf8b37081ef2b02887cfc246355405))
* reorg ([67423c9](https://github.com/raiderrobert/napoln/commit/67423c96317c64576a508d36ed22b073ccf1b70e))

## [0.2.5](https://github.com/raiderrobert/napoln/compare/v0.2.4...v0.2.5) (2026-04-16)


### Bug Fixes

* change bundled skill ([dff4f1d](https://github.com/raiderrobert/napoln/commit/dff4f1d25b4dd2a0241f29b31507117a62a3620b))
* **tests:** block PATH agent detection in upgrade tests ([f656f33](https://github.com/raiderrobert/napoln/commit/f656f333ff1817e9218029b78b6c75f8faabe357))


### Documentation

* remove spec mention ([3c3386b](https://github.com/raiderrobert/napoln/commit/3c3386ba46d3eaf6893cdf2a1c002f734be460d8))

## [0.2.4](https://github.com/raiderrobert/napoln/compare/v0.2.3...v0.2.4) (2026-04-15)


### Features

* add `napoln setup` to choose default agents ([#16](https://github.com/raiderrobert/napoln/issues/16)) ([e8d78a6](https://github.com/raiderrobert/napoln/commit/e8d78a6f74c3c2dfa6fb02d422b594bbb324645b))

## [0.2.3](https://github.com/raiderrobert/napoln/compare/v0.2.2...v0.2.3) (2026-04-15)


### Features

* mark already-installed skills as pre-checked in picker ([d615b58](https://github.com/raiderrobert/napoln/commit/d615b5814d3d13f56aeaff2ecacb4df1ce67c991))


### Bug Fixes

* distinct color for checked skill picker indicator ([3e0a0d6](https://github.com/raiderrobert/napoln/commit/3e0a0d6e560606a9a0c9b8ec0d0e1c2166b166bf))
* skill picker indicators render cleanly across terminals ([d257369](https://github.com/raiderrobert/napoln/commit/d257369fc15a97bb37afd4bf9137499e1ddebf61))
* **tests:** isolate cwd in CLI fixture to prevent project-scope leakage ([#15](https://github.com/raiderrobert/napoln/issues/15)) ([5b9c2e4](https://github.com/raiderrobert/napoln/commit/5b9c2e4321b81950d9e1ae89cf49a2de53d7ac4b))
* use ASCII checkbox indicators in skill picker ([c3c862a](https://github.com/raiderrobert/napoln/commit/c3c862afae8fc3b03ba5d406513c8ea8a23563e7))

## [0.2.2](https://github.com/raiderrobert/napoln/compare/v0.2.1...v0.2.2) (2026-04-14)


### Bug Fixes

* improve interactive skill picker display ([9cae2e7](https://github.com/raiderrobert/napoln/commit/9cae2e7aea70f7f70235b77e6174b925b0f4f679))
* skill picker highlight no longer fills entire line ([1492f43](https://github.com/raiderrobert/napoln/commit/1492f4344aa7f4f131dec0476a78c7425f6e2d61))

## [0.2.1](https://github.com/raiderrobert/napoln/compare/v0.2.0...v0.2.1) (2026-04-14)


### Bug Fixes

* don't hardcode version in test_version assertion ([443d4cc](https://github.com/raiderrobert/napoln/commit/443d4cc6dbcdc6cbe32b47a2e00e5ee95bd3b369))


### Documentation

* update README, ARCHITECTURE, CONTRIBUTING, AGENTS.md for 7-command CLI ([9d0ad9c](https://github.com/raiderrobert/napoln/commit/9d0ad9c26e200c89bdfe53afe6d18f987278e922))

## [0.2.0](https://github.com/raiderrobert/napoln/compare/v0.1.0...v0.2.0) (2026-04-14)


### ⚠ BREAKING CHANGES

* Removed commands: status, diff, resolve, sync, doctor, gc, telemetry.

### Features

* add --paths flag to list command ([90f2d86](https://github.com/raiderrobert/napoln/commit/90f2d8666cdcb7ef7bde13f72b0b5c7f2460134c))
* add --skill '*' for multi-skill repo installs ([a0ab2d4](https://github.com/raiderrobert/napoln/commit/a0ab2d4e0787ac3a9fca309826aef55375cd17f9))
* initial project structure and core modules ([27bb6b0](https://github.com/raiderrobert/napoln/commit/27bb6b0494305926964ef5fa54defbecaf409443))
* interactive skill picker for multi-skill repos ([aa8b14f](https://github.com/raiderrobert/napoln/commit/aa8b14f741e2ebc9db1b03f3ef1ee9d82d4a6f68))


### Bug Fixes

* catch ReflinkImpossibleError on Linux (ext4) ([094161c](https://github.com/raiderrobert/napoln/commit/094161cd18b800b8666be4e9879225118019cb17))
* don't update manifest/provenance when upgrade has conflicts ([2c62303](https://github.com/raiderrobert/napoln/commit/2c62303919c9e67fba450ef5d346c2cff22a09d0))
* list output formatting ([cf32983](https://github.com/raiderrobert/napoln/commit/cf329832b5edf220809bb241d62d21031475cb89))
* project-scope test needs explicit --agents on CI ([b22a9de](https://github.com/raiderrobert/napoln/commit/b22a9ded623d1b06326eaa1aee71fabde3cbbdea))
* rename --long to --verbose/-v for list command ([f9b203b](https://github.com/raiderrobert/napoln/commit/f9b203b2a932f9071be1e383d04033f4757e84e7))
* rename --paths to --long/-l for list command ([34c2ba5](https://github.com/raiderrobert/napoln/commit/34c2ba5d088c8aed9bb73c787ce4a1e9d1a45182))
* resolve git versions properly from tags, refs, or HEAD hash ([f0c161c](https://github.com/raiderrobert/napoln/commit/f0c161c33b6e2551bc4bbb242eb722af7a7cae2e))
* resolve test failures in CLI config and BDD agent detection ([6db5c26](https://github.com/raiderrobert/napoln/commit/6db5c263b28b6040edc4bf7f4e67f3e8a976bcce))
* show agent dirs (.claude, .cursor, .agents) in list header ([a8b9693](https://github.com/raiderrobert/napoln/commit/a8b9693607323027ccc90b06eac93a6abffff9e9))
* show agent names instead of paths in list header ([62ecd30](https://github.com/raiderrobert/napoln/commit/62ecd30f9330f50fa05200a10b208b3bdc6e7c3a))


### Documentation

* add brainstorm context prompt for resuming later ([36e24af](https://github.com/raiderrobert/napoln/commit/36e24afaf67b0cb67fd3e3570ae7a8bff881b222))
* clean up ARCHITECTURE.md language ([693221d](https://github.com/raiderrobert/napoln/commit/693221def9ca98185f1a889ca80b17a15b8fdc09))
* CLI redesign spec with BDD scenarios ([f7a3c4e](https://github.com/raiderrobert/napoln/commit/f7a3c4ee204edcf30d5fed50f92e872bc1880fa2))
* initial project vision and design principles ([8daaf93](https://github.com/raiderrobert/napoln/commit/8daaf9393937f499bd64ae18f5ac9c3f25386893))
* move design principles and prior art to ARCHITECTURE.md ([0608221](https://github.com/raiderrobert/napoln/commit/06082216d9559ae43c78c28e292bdd6e96720f5f))
* remove closing quote ([d5d32b2](https://github.com/raiderrobert/napoln/commit/d5d32b25b0d2f8b5b1e7d1cc4d43896dc55cab9b))
* rewrite README per writing-readmes skill ([de74e72](https://github.com/raiderrobert/napoln/commit/de74e72a1352749feba5a28cb81191e4c63381e9))
* rewrite README with real usage examples and Napoleon Dynamite quotes ([34629cb](https://github.com/raiderrobert/napoln/commit/34629cbb4cd1f2bf8ba087340dac3b688435c121))


### Code Refactoring

* reduce CLI from 13 commands to 7 ([3ab63e1](https://github.com/raiderrobert/napoln/commit/3ab63e185005cd676da2284b01e6bf2006a7c500))
