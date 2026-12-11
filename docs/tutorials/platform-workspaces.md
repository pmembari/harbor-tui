# Platform TUI: choose Harbor or AWS (development preview)

The unified `platform-tui` command opens a two-workspace menu, using the same dark
Textual theme as Harbor TUI. **This guide describes the `develop` branch.**
The figures below are illustrative terminal wireframes, not screenshots.

## 1. Start and choose a workspace

```bash
git switch develop
pip install -e .
platform-tui
```

```text
┌ Platform TUI ──────────────────────────────────────────────────────────┐
│ PLATFORM TUI  |  Choose a workspace                                   │
│ One terminal, multiple platforms. Choose Harbor or AWS / S3.          │
│                                                                       │
│ [ Harbor Registry                ] [ AWS & S3                     ]    │
│ [ Projects / repos / artifacts   ] [ Buckets / objects / EC2       ]    │
│                                                                       │
│ Harbor registry: [ registry.example.org                         ]     │
│ AWS profile:     [ development                                  ]     │
│ AWS region:      [ eu-west-1                                    ]     │
│ S3 endpoint:     [ https://s3.example.org (optional)            ]     │
└───────────────────────────────────────────────────────────────────────┘
```

Choose **Harbor Registry** to open the existing Harbor application. Harbor credentials
are only loaded when Harbor is selected. Choose **AWS & S3** to open the new
read-only AWS workspace. The AWS profile can be blank to use Boto3's standard
credential chain. Selecting AWS opens an authentication screen. Choose Connect to verify existing credentials, or SSO login to initiate AWS CLI v2 device authorization from the application. AWS may open a browser for MFA. The CLI must be installed and the SSO profile configured already. Reconnect in the explorer returns to authentication. Custom endpoints are verified using bucket listing rather than STS.
The S3 endpoint is optional; use it for MinIO/Ceph. HTTPS is required except
for localhost. Click **Workspaces** or press **q** within AWS to return to the menu;
quit Harbor to return to the menu.

## 2. AWS / S3: browse buckets and objects

```text
┌ Platform TUI | AWS & S3 ───────────────────────────────────────────────┐
│ AWS / S3 Explorer                                                     │
│ AWS profile: development | Region: eu-west-1                           │
│ s3://results-bucket/processing/                                       │
│ Filter displayed rows [ .tif                                   ]      │
│ [Buckets] [AWS identity] [EC2 instances] [Refresh]                    │
│ [Back] [Inspect] [Versions] [Next page] [Copy S3 URI]                  │
│ [Copy view JSON] [Save report] [Workspaces]                            │
│                                                                       │
│ Name                         Kind       Size       Modified          │
│ > overview-vv-low-res.tif     Object     6090000    ...               │
│   rgb-composite.tif          Object     259120000  ...               │
│                                                                       │
│ Details                                                               │
│ { "uri": "s3://results-bucket/processing/overview-vv-low-res.tif",  │
│   "ContentType": "image/tiff", "ContentLength": 6090000 }            │
└───────────────────────────────────────────────────────────────────────┘
```

Open a bucket with **Enter**, then open prefixes (folders) the same way.
Select an object and press **Enter** or **Inspect** for HEAD metadata.
**Versions** shows up to 100 versions and delete markers. **Next page**
loads the next bounded listing page. The filter narrows only currently
loaded rows; it does not search the entire bucket. **Back** navigates up.
**Copy S3 URI**, **Copy view JSON**, and **Save report** produce text rather
than screenshots. Redaction is best effort, so review before sharing.

## 3. AWS: identity and EC2 inventory

```text
┌ Platform TUI | AWS & S3 ───────────────────────────────────────────────┐
│ [Buckets] [AWS identity] [EC2 instances] [Refresh]                    │
│ AWS / STS / identity                                                  │
│                                                                       │
│ Details                                                               │
│ { "account": "123456789012",                                         │
│   "arn": "arn:aws:iam::123456789012:role/example",                   │
│   "profile": "development", "region": "eu-west-1" }                  │
└───────────────────────────────────────────────────────────────────────┘
```

**AWS identity** uses STS `GetCallerIdentity`. **EC2 instances** uses
`DescribeInstances`, bounded to the first 100 instances in the configured
region. These are native AWS service calls, not commands passed to a shell.
A custom S3 endpoint applies only to S3 requests; STS/EC2 still target AWS.

## 4. CLI examples

```bash
platform-tui --profile development aws identity
platform-tui --profile development aws s3 buckets
platform-tui --profile development aws s3 ls results-bucket processing/
platform-tui --profile development aws s3 inspect results-bucket processing/item.json
platform-tui --profile development aws s3 versions results-bucket processing/item.json
platform-tui --profile development --region eu-west-1 aws ec2 instances

# Existing Harbor CLI remains available:
harbor-tui --registry registry.example.org project list
platform-tui --registry registry.example.org harbor project list
```

## Security and current limitations

The first AWS workspace is deliberately **read-only**. Uploads, deletes, moves,
transfers, sync, presigned URLs and arbitrary AWS CLI subcommands are not present.
Some S3 policies allow object listing but deny metadata or version inspection;
the UI reports authorization failures without treating them as empty results.
AWS accounts and custom endpoints have **not** been integration-tested here.
The selected workspaces currently run sequentially as full-screen Textual apps,
not as in-place panels of a single App.
