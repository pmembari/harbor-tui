# Platform TUI: Harbor and AWS/S3

Use the permanent explorer described in the [unified workspace guide](unified-workspace.md). The toolbar switches between Harbor and S3 without restarting the application.

## S3 browsing

Choose Authentication, select a profile or credential source and open a known bucket. Browse prefixes with Enter; double-click a raster to open GeoKit. Filters apply to loaded rows. Metadata and version inspection depend on IAM permissions. See [GeoKit mapping](geokit.md).

S3 supports downloads, explicitly confirmed uploads and non-overwriting copies; recursive sync and deletion are not implemented. Custom HTTPS endpoints are supported, but STS and EC2 are disabled for custom endpoints.

## CLI examples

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


Live cloud and terminal graphics require environment-specific validation. Review diagnostic exports before sharing.
