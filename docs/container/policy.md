# Container security

Two Rocky Linux 9 stages use the same Python 3.12 ABI. The builder produces wheels and an isolated environment; the runtime contains only Python, certificates and the installed environment. Run as UID/GID 2000, with no embedded credentials or Docker socket. Prefer read-only root filesystem, dropped capabilities and no-new-privileges. Base tags and dependency ranges must be locked to reviewed digests and hashes before a production release. Scan the final image and review findings before publishing. External pull engines are deliberately not bundled.
