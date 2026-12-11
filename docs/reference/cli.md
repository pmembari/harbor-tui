# Interactive browser reference

| Option | Meaning | Default |
| --- | --- | --- |
| --registry | HTTPS Harbor host or URL | Required |
| --username | Username override | Environment, config or prompt |
| --engine | auto, docker or podman | auto |
| --download-dir | Default file destination | HARBOR_DOWNLOAD_DIR or ./harbor-downloads |
| --debug | Enable private diagnostic log | Off |
| --help | Show CLI help | |

Environment: HARBOR_USERNAME, HARBOR_SECRET, DOCKER_CONFIG, HARBOR_DOWNLOAD_DIR.

For noninteractive project/artifact operations and controlled writes see the [management CLI reference](management-cli.md).

| Key | Action |
| --- | --- |
| Enter | Open highlighted row |
| Esc | Back |
| r | Refresh |
| p | Pull selected artifact |
| c | Local client diagnostics |
| q | Quit |
| Tab | Move focus |

The preferred engine is not a strict requirement: the other operational engine may be selected if the preferred one is unavailable. The filter applies only to the current view.
