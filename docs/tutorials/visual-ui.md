# Visual UI guide

These annotated terminal wireframes use fictional data and reproduce the main controls from the application source. They are illustrative, not screenshots; layout varies with terminal size and version.

See [architecture and relationship graphs](../explanation/relationship-graphs.md) for a map of UI navigation and registry relationships.

## 1. Connect and browse

```text
┌ TUI Platform — Projects ──────────────────────────────┐
│ Projects                                            │
│ Search or filter current view: [ platform        ]  │ ①
│ ● Connected | https://registry.example.org          │
│ [Platform operations (m)] [Registry tree (t)]        │ ②
│ [Reconnect (a)]                                     │
│ Project                       Repositories          │
│ > platform                    12                    │ ③
│   processing                   8                    │
│ ◇ Artifact details                                  │ ④
└─────────────────────────────────────────────────────┘
```

1. Type a filter to narrow the current table.
2. Open management or the registry tree with the buttons or shortcuts.
3. Select a row and press Enter to drill down from project to repository to artifact.
4. Highlight an artifact to inspect its metadata. Press Esc to go back, r to refresh, c to check clients.

## 2. Registry tree and metadata

```text
┌ Registry path explorer ─────────────────────────────┐
│ Filter loaded paths or metadata (Enter) [ worker ]  │
│ Expand a node to load its children.                 │
│ ▼ registry.example.org     │ Inspection             │
│   ▼ platform              │ digest: sha256:…        │
│     ▼ services            │ tags: 2.4.0             │
│       ▼ worker            │                        │
│         > artifact        │                        │
│ [Advanced query] [Close]                            │
└─────────────────────────────────────────────────────┘
```

Press t from the browser. Expand nodes to fetch children, select a resource to inspect it, and filter loaded paths. Filtering loaded nodes is not a registry-wide search.

## 3. Advanced inventory query

```text
┌ Advanced registry query ────────────────────────────┐
│ Scope:       [ artifacts ▼ ]                        │
│ Project glob [ platform*   ]                        │
│ Path glob    [ services/*  ]                        │
│ Kind         [ Image ▼     ]                        │
│ Severity     [ High ▼      ]                        │
│ [Run query] [Close]                                 │
│ Results: matching resources                         │
└─────────────────────────────────────────────────────┘
```

Open Advanced query from the registry tree. Select projects, repositories, artifacts or tags. Use glob patterns to narrow the search and kind/severity filters where applicable. Click Run query. Queries are read-only and bounded to 100 pages and 100 matches; results are not necessarily exhaustive. Unknown scan status is not a clean scan.

## 4. Platform operations: read and write

```text
┌ Platform operations ────────────────────────────────┐
│ Operation [ artifact scan ▼ ]                       │ ①
│ Project   [ platform        ]                       │
│ Repository[ services/worker ]                       │ ②
│ Reference [ 2.4.0           ]                       │
│ Permissions are checked against Harbor              │ ③
│ [Preview / Run read] [Approve write] [Close]        │ ④
│ Result / command preview                            │
└─────────────────────────────────────────────────────┘
```

1. Press m and choose the operation.
2. Fill the fields required by that operation.
3. Check the target and permission status.
4. Click Preview / Run read. Reads return results; writes require a valid preview and explicit approval. Approve write remains unavailable when prerequisites or permissions are missing.

| Situation | Operation to select | What to verify |
| --- | --- | --- |
| Inventory | project list, repo list, artifact list, tag list | Scope and returned rows |
| Create project | project create | Name, private/public setting |
| Publish image | image push | Local source, target and tag |
| Publish CWL/OCI | artifact push | File, artifact and media types |
| Publish Helm | chart push | Package and destination namespace |
| Inspect or scan | artifact inspect, artifact scan | Repository and reference |
| Manage tags | tag create, tag delete | Digest and tag |
| Retire resources | artifact delete, repo delete, project delete | Exact target and impact |
| Promote artifact | artifact copy | Execution blocked pending source authorization verification |

External clients must already be authenticated. Never treat a preview as successful execution. Deletion can be irreversible; inspect the target before approving. See [platform workflows](workflows-platform.md) for CLI equivalents.

## 5. Pull an artifact and choose a folder

```text
┌ Pull artifact ──────────────────────────────────────┐
│ Review the artifact and destination                 │
│ Reference: platform/workflows/flood:1.2.0           │
│ Download directory [ /home/user/Downloads ] [Browse]│
│ [Cancel] [Pull artifact]                            │
└─────────────────────────────────────────────────────┘
                  Browse
┌ Select download directory ──────────────────────────┐
│ Path [ /home/user/Downloads ] [Home] [Up] [Go]       │
│ > harbor                                            │
│ New folder name [           ] [Create folder]       │
│ [Cancel] [Use folder]                               │
└─────────────────────────────────────────────────────┘
```

Select an artifact and press p. Review the client and reference. For file artifacts choose Browse, navigate to the desired directory and click Use folder. Confirm Pull artifact. Container images go into the selected engine's image store instead.

## 6. Reconnect and recover access

```text
┌ Refresh registry access ────────────────────────────┐
│ Username [ operator ]                               │
│ Optional CLI secret [             ]                 │
│ [Reload Docker] [Cancel] [Connect]                   │
└─────────────────────────────────────────────────────┘
```

Press a. Leave the secret blank to reuse saved Docker credentials or enter a CLI secret to override them. If OIDC-backed projects disappear, refresh the Harbor browser session first. A failed reconnect retains the previous session. Never include secrets in screenshots or reports.

See [troubleshooting](../operations/troubleshooting.md) for authentication and permission errors.
