# Automatic updates — unified Setup only

This file is retained as a compatibility pointer for older project notes. The
former code-only `WitAnime-Downloader-Update.zip` workflow is retired.

There is exactly one supported Windows distribution/update transaction:

- Initial install: the user runs `WitAnime-Downloader-Setup.exe`.
- In-app update: the app offers **Update now** or **Later**; Update now launches a
  temporary copy of the same installed Setup executable.
- Setup downloads only the fixed Windows release ZIP and SHA-256 sidecar from the
  configured public GitHub repository, validates the release and package, stages
  the full application/runtime, and performs a rollback-capable directory swap.

Direct source/development launches do not check GitHub Releases and cannot invoke
the update installer. The source tree and the installed-user tree stay independent.

See [UNIFIED_INSTALLER_DEPLOYMENT.md](UNIFIED_INSTALLER_DEPLOYMENT.md) for the
maintainer build, exact three-asset release contract, verification, data migration,
and Windows testing requirements.
