# Changelog

Each release separates user-facing changes from technical changes. Users can
skip the technical section; it records maintenance and development work.

See our [user-facing-issues](https://github.com/PHACDataHub/CAN-SR-django/issues?q=is%3Aissue+state%3Aopen+label%3Auser-facing) for a list of open user-facing features and bugs that we're already aware of. 

## [8.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v7.0.0...v8.0.0) (2026-12-24)


### User-facing changes

* de-duplication tweaks ([#128](https://github.com/PHACDataHub/CAN-SR-django/issues/128)) ([d0186ea](https://github.com/PHACDataHub/CAN-SR-django/commit/d0186ea0ef424a7e91088358b7c65974c9899c93))

## [7.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v6.0.0...v7.0.0) (2026-12-22)


### User-facing changes

* de-duplication and (partial) data-provider API ingestion ([#123](https://github.com/PHACDataHub/CAN-SR-django/issues/123)) ([f033efc](https://github.com/PHACDataHub/CAN-SR-django/commit/f033efcdfb54d422a4cc0ec59ad2d81c43507fc8))

## [6.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v5.0.0...v6.0.0) (2026-12-18)


### User-facing changes

* show name of user who validated screening status ([#122](https://github.com/PHACDataHub/CAN-SR-django/issues/122)) ([c2b5c47](https://github.com/PHACDataHub/CAN-SR-django/commit/c2b5c4792b86606bcba19ab17bc8d907be81f990))
* workload reduction page ([#120](https://github.com/PHACDataHub/CAN-SR-django/issues/120)) ([172a342](https://github.com/PHACDataHub/CAN-SR-django/commit/172a3426b5ebb140f4099d1aee56d9f6e59a88b5))


### Tech-only changes

* fix flaky tests ([#118](https://github.com/PHACDataHub/CAN-SR-django/issues/118)) ([c7805c4](https://github.com/PHACDataHub/CAN-SR-django/commit/c7805c42750b2c84b68ee47572e928fd700848b3))
* port selenium tests (duplicate, not replace) to playwright ([#119](https://github.com/PHACDataHub/CAN-SR-django/issues/119)) ([89e6165](https://github.com/PHACDataHub/CAN-SR-django/commit/89e6165f7078c9f34ab724d9723750019ddf0184))

## [5.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v4.0.0...v5.0.0) (2026-12-17)


### User-facing changes

* add excel export to tabular dataset views ([#114](https://github.com/PHACDataHub/CAN-SR-django/issues/114)) ([32cd6af](https://github.com/PHACDataHub/CAN-SR-django/commit/32cd6af1265beee51be2bebc830c0ac9423ca315))
* labeling ambiguous/low-confidence as screen-in ([#115](https://github.com/PHACDataHub/CAN-SR-django/issues/115)) ([6dbeb0b](https://github.com/PHACDataHub/CAN-SR-django/commit/6dbeb0b55d10de2c88a2d5353c9152ba62d33f46))
* more tweaks ([#112](https://github.com/PHACDataHub/CAN-SR-django/issues/112)) ([3fc6660](https://github.com/PHACDataHub/CAN-SR-django/commit/3fc66602b0f78bc7d081fd2428db2aca110cfb34))

## [4.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v3.5.0...v4.0.0) (2026-12-08)


### User-facing changes

* citation level human validation, closes [#90](https://github.com/PHACDataHub/CAN-SR-django/issues/90) ([#110](https://github.com/PHACDataHub/CAN-SR-django/issues/110)) ([abd2e46](https://github.com/PHACDataHub/CAN-SR-django/commit/abd2e461b4f55f0a854122c748f8d3fea0d26a78))
* even more task monitoring stuff ([#105](https://github.com/PHACDataHub/CAN-SR-django/issues/105)) ([5738290](https://github.com/PHACDataHub/CAN-SR-django/commit/57382900f79c558a943feb998a8ff406d3168d5a))
* pdf scroll issue, closes [#89](https://github.com/PHACDataHub/CAN-SR-django/issues/89) ([#106](https://github.com/PHACDataHub/CAN-SR-django/issues/106)) ([d546be1](https://github.com/PHACDataHub/CAN-SR-django/commit/d546be161df515a0e427c56a1c0de4997ec021fa))
* simplify by only having single human answers per question ([#109](https://github.com/PHACDataHub/CAN-SR-django/issues/109)) ([52a0348](https://github.com/PHACDataHub/CAN-SR-django/commit/52a0348dd6b5b5e39ec5151cdae542d63f80de20))

## [3.5.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v3.4.0...v3.5.0) (2026-12-03)


### User-facing changes

* Add linkage records to monitor workflows at the granular task level ([#103](https://github.com/PHACDataHub/CAN-SR-django/issues/103)) ([75c69ae](https://github.com/PHACDataHub/CAN-SR-django/commit/75c69ae402a780a9baa20c294bd33e589850aa57))

## [3.4.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v3.3.0...v3.4.0) (2026-12-01)


### User-facing changes

* add concurrent workers ([#99](https://github.com/PHACDataHub/CAN-SR-django/issues/99)) ([e4fc246](https://github.com/PHACDataHub/CAN-SR-django/commit/e4fc246c3a6691f008f4d308fb694bd2ddfb86cc))
* enqueue tasks by citation then question, closer to depth-first ([#100](https://github.com/PHACDataHub/CAN-SR-django/issues/100)) ([ddc02df](https://github.com/PHACDataHub/CAN-SR-django/commit/ddc02df563c6ef0694863095973c964cedcd606f))


### Tech-only changes

* **master:** release 3.3.0 ([#101](https://github.com/PHACDataHub/CAN-SR-django/issues/101)) ([774bd4b](https://github.com/PHACDataHub/CAN-SR-django/commit/774bd4badc6a0d54179018a2e6dd5800131b6888))

## [3.3.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v3.2.0...v3.3.0) (2026-12-01)


### User-facing changes

* add concurrent workers ([#99](https://github.com/PHACDataHub/CAN-SR-django/issues/99)) ([e4fc246](https://github.com/PHACDataHub/CAN-SR-django/commit/e4fc246c3a6691f008f4d308fb694bd2ddfb86cc))
* enqueue tasks by citation then question, closer to depth-first ([#100](https://github.com/PHACDataHub/CAN-SR-django/issues/100)) ([ddc02df](https://github.com/PHACDataHub/CAN-SR-django/commit/ddc02df563c6ef0694863095973c964cedcd606f))

## [3.2.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v3.1.0...v3.2.0) (2026-11-30)


### User-facing changes

* more task tweaks ([#97](https://github.com/PHACDataHub/CAN-SR-django/issues/97)) ([283b522](https://github.com/PHACDataHub/CAN-SR-django/commit/283b522e6d8a20581fb026d064ef6a3b2e7c0953))

## [3.1.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v3.0.0...v3.1.0) (2026-11-30)


### User-facing changes

* remove task limit, just run 100 first citations ([#95](https://github.com/PHACDataHub/CAN-SR-django/issues/95)) ([baca91c](https://github.com/PHACDataHub/CAN-SR-django/commit/baca91c6dce15526204b47b7db353b892624e191))

## [3.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v2.1.0...v3.0.0) (2026-11-27)


### User-facing changes

* add deletion of screening questions and PDF ([#87](https://github.com/PHACDataHub/CAN-SR-django/issues/87)) ([3607cf1](https://github.com/PHACDataHub/CAN-SR-django/commit/3607cf1c1190af131cb54ae3ed4e1a95083f5765))
* add doi field, auto PDF downloads ([#83](https://github.com/PHACDataHub/CAN-SR-django/issues/83)) ([201ac59](https://github.com/PHACDataHub/CAN-SR-django/commit/201ac590eb3658517df5e7c90cca763b0f01e9cf))
* lots of small changes ([#94](https://github.com/PHACDataHub/CAN-SR-django/issues/94)) ([fce73d9](https://github.com/PHACDataHub/CAN-SR-django/commit/fce73d9e130f7761ea9624d3ec30a58de01396e2))
* run all tasks ([#93](https://github.com/PHACDataHub/CAN-SR-django/issues/93)) ([e81e2f9](https://github.com/PHACDataHub/CAN-SR-django/commit/e81e2f917c9d78c4ddec7077a3d71057b45ac8b7))

## [2.1.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v2.0.0...v2.1.0) (2026-10-26)


### User-facing changes

* first deployment tweaks ([#72](https://github.com/PHACDataHub/CAN-SR-django/issues/72)) ([5470bc7](https://github.com/PHACDataHub/CAN-SR-django/commit/5470bc7a4b78313f6b80d3f4821b909290f2ac56))

## [2.0.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v1.1.0...v2.0.0) (2026-10-21)


### User-facing changes

* include release changelog link ([#68](https://github.com/PHACDataHub/CAN-SR-django/issues/68)) ([2f314bd](https://github.com/PHACDataHub/CAN-SR-django/commit/2f314bddd1e5fa227aa99d4f38f56801b586bfcc))


### Tech-only changes

* test chore PR ([#67](https://github.com/PHACDataHub/CAN-SR-django/issues/67)) ([88fbcc5](https://github.com/PHACDataHub/CAN-SR-django/commit/88fbcc5e74b7a32852b89a56ee27ea9267576d9c))

## [1.1.0](https://github.com/PHACDataHub/CAN-SR-django/compare/v1.0.0...v1.1.0) (2026-10-21)


### User-facing changes

* test feature PR ([#66](https://github.com/PHACDataHub/CAN-SR-django/issues/66)) ([0079f03](https://github.com/PHACDataHub/CAN-SR-django/commit/0079f031f197ecda0419d0758fe6332e4b9defbb))
* test fix PR ([#64](https://github.com/PHACDataHub/CAN-SR-django/issues/64)) ([cf691f6](https://github.com/PHACDataHub/CAN-SR-django/commit/cf691f6b93b690cc934dc6492d52ef05c1d687aa))

## 1.0.0

Initial version baseline. Earlier changes are not included in this changelog.
