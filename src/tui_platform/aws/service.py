"""AWS/S3 operations. Uses the standard AWS credential provider chain.

Inspired by s3duck-tui's workflows, but independently implemented with Boto3.
Never stores credentials or executes shell commands.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tempfile
import os
from urllib.parse import urlsplit

from .cancellation import checkpoint

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound


class CloudError(RuntimeError):
    """Sanitized AWS error safe to display in the TUI."""

    def __init__(self, message, *, code="", operation="", http_status=None):
        super().__init__(message)
        self.code, self.operation, self.http_status = code, operation, http_status

    @property
    def denied(self):
        return self.code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "Forbidden", "403")


def check_endpoint(endpoint: str | None) -> str | None:
    if not endpoint:
        return None
    parts = urlsplit(endpoint)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        (parts.scheme != "https" and not (parts.scheme == "http" and local))
        or not parts.hostname or parts.username or parts.password
        or parts.path not in ("", "/") or parts.query or parts.fragment
        or any(c.isspace() for c in endpoint)
    ):
        raise ValueError("S3 endpoint must be HTTPS (HTTP allowed only on localhost)")
    try:
        _ = parts.port
    except ValueError as exc:
        raise ValueError("Invalid S3 endpoint port") from exc
    return endpoint.rstrip("/")


def profiles() -> list[str]:
    """List named profiles; the implicit/default AWS credential chain also works."""
    return boto3.Session().available_profiles


def printable(value):
    """Serialize SDK date values without leaking credential objects."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): printable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [printable(v) for v in value]
    return value


def safe_error(exc: Exception) -> CloudError:
    if isinstance(exc, ProfileNotFound):
        return CloudError("AWS profile not found. Check ~/.aws/config or AWS_PROFILE.")
    if isinstance(exc, NoCredentialsError):
        return CloudError("AWS credentials unavailable. Configure an AWS profile or SSO session.")
    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "Unknown"))
        allowed = "".join(c for c in code if c.isalnum() or c in "_-")[:60]
        return CloudError("AWS request rejected (" + (allowed or "Unknown") + "). Check identity, region and permissions.", code=allowed, operation=exc.operation_name, http_status=exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode"))
    if isinstance(exc, BotoCoreError):
        return CloudError("AWS service unavailable or authentication failed. Verify profile, SSO session and network.")
    return CloudError("AWS operation failed (" + type(exc).__name__ + ").")


class Cloud:
    """Minimal reusable adapter for AWS and compatible S3 endpoints."""

    def __init__(self, profile: str | None = None, region: str | None = None,
                 endpoint: str | None = None, session=None):
        self.profile = profile or None
        self.region = region or None
        self.endpoint = check_endpoint(endpoint)
        try:
            self.session = session or boto3.Session(profile_name=self.profile, region_name=self.region)
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None

    def client(self, service: str):
        if self.endpoint and service != "s3":
            raise CloudError("AWS-only service unavailable for a custom S3 endpoint.", code="UnsupportedProvider")
        kw = {}
        if service == "s3" and self.endpoint:
            kw["endpoint_url"] = self.endpoint
        return self.session.client(service, **kw)

    def identity(self) -> dict:
        try:
            d = self.client("sts").get_caller_identity()
            return {"account": d.get("Account"), "arn": d.get("Arn"), "user_id": d.get("UserId"),
                    "profile": self.profile or "default", "region": self.region or self.session.region_name or "default"}
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None

    def buckets(self) -> list[dict]:
        try:
            d = self.client("s3").list_buckets()
            return [{"name": b["Name"], "created": printable(b.get("CreationDate")),
                     "region": b.get("BucketRegion") or ""} for b in d.get("Buckets", [])]
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None

    def objects(self, bucket: str, prefix: str = "", token: str | None = None,
                page_size: int = 200) -> dict:
        """One bounded page; '/' delimiter makes S3 key prefixes navigable."""
        if not bucket or not 1 <= page_size <= 1000:
            raise ValueError("Invalid bucket or page size")
        args = {"Bucket": bucket, "Prefix": prefix, "Delimiter": "/", "MaxKeys": page_size}
        if token:
            args["ContinuationToken"] = token
        try:
            data = self.client("s3").list_objects_v2(**args)
            folders = [x["Prefix"] for x in data.get("CommonPrefixes", [])]
            objects = [{"key": x["Key"], "size": x.get("Size", 0),
                        "modified": printable(x.get("LastModified")), "storage_class": x.get("StorageClass", ""),
                        "etag": x.get("ETag", "")}
                       for x in data.get("Contents", []) if x.get("Key") != prefix]
            return {"folders": folders, "objects": objects,
                    "next_token": data.get("NextContinuationToken")}
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None

    def object_details(self, bucket: str, key: str) -> dict:
        if not bucket or not key:
            raise ValueError("Bucket and object key are required")
        try:
            d = self.client("s3").head_object(Bucket=bucket, Key=key)
            keys = ("ContentLength", "ContentType", "ETag", "LastModified", "StorageClass",
                    "VersionId", "ServerSideEncryption", "Metadata", "CacheControl", "ContentEncoding")
            return {"uri": f"s3://{bucket}/{key}", **printable({k: d[k] for k in keys if k in d})}
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None

    def versions(self, bucket: str, key: str) -> list[dict]:
        try:
            d = self.client("s3").list_object_versions(Bucket=bucket, Prefix=key, MaxKeys=100)
            return [{"version_id": v.get("VersionId"), "latest": v.get("IsLatest", False),
                     "size": v.get("Size"), "modified": printable(v.get("LastModified")),
                     "deleted": deleted}
                    for deleted, group in ((False, d.get("Versions", [])), (True, d.get("DeleteMarkers", [])))
                    for v in group if v.get("Key") == key]
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None

    def request(self, operation, **kwargs):
        checkpoint()
        try:
            return getattr(self.client("s3"), operation)(**kwargs)
        except (BotoCoreError, ClientError) as exc:
            raise safe_error(exc) from None

    def inventory(self, bucket, prefix="", limit=100000):
        """Bounded recursive metadata scan; never downloads object bodies."""
        rows, token = [], None
        while len(rows) < limit:
            args = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": min(1000, limit-len(rows))}
            if token:
                args["ContinuationToken"] = token
            data = self.request("list_objects_v2", **args)
            rows.extend({"key": item["Key"], "size": item.get("Size", 0),
                         "modified": printable(item.get("LastModified")),
                         "etag": item.get("ETag", ""), "storage_class": item.get("StorageClass", "")}
                        for item in data.get("Contents", []))
            token = data.get("NextContinuationToken")
            if not token:
                break
        return {"objects": rows, "complete": not bool(token), "prefix": prefix}

    def inspect_prefix(self, bucket, prefix=""):
        count = size = 0
        token = None
        for _ in range(100):
            args = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
            if token:
                args["ContinuationToken"] = token
            data = self.request("list_objects_v2", **args)
            for item in data.get("Contents", []):
                count += 1
                size += item.get("Size", 0)
            token = data.get("NextContinuationToken")
            if not token:
                break
        return {"bucket": bucket, "prefix": prefix, "objects": count, "bytes": size, "complete": not bool(token)}

    def upload(self, bucket, key, filename):
        if not bucket or not key:
            raise ValueError("Bucket and key required")
        with Path(filename).expanduser().open("rb") as stream:
            self.request("put_object", Bucket=bucket, Key=key, Body=stream, IfNoneMatch="*")
        return {"uploaded": f"s3://{bucket}/{key}"}

    def download(self, bucket, key, filename, progress=None):
        target = Path(filename).expanduser()
        if target.is_dir():
            name = key.rsplit("/", 1)[-1]
            if name in ("", ".", ".."):
                raise ValueError("Specify a local filename for this object")
            target = target / name
        if target.exists() or target.is_symlink():
            raise ValueError("Local destination file already exists; choose a different filename")
        if not target.parent.is_dir():
            raise ValueError("Local destination parent directory does not exist")
        received = 0
        response = self.request("get_object", Bucket=bucket, Key=key)
        body = response["Body"]
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                temporary = stream.name
                try:
                    for chunk in body.iter_chunks(chunk_size=1024*1024):
                        checkpoint()
                        stream.write(chunk)
                        received += len(chunk)
                        if progress:
                            progress(received, response.get("ContentLength"))
                    stream.flush()
                    if response.get("ContentLength") is not None and received != response["ContentLength"]:
                        raise ValueError("Incomplete download; destination not created")
                    checkpoint()
                    os.link(temporary, target)
                finally:
                    os.unlink(temporary)
        finally:
            body.close()
        return {"downloaded": f"s3://{bucket}/{key}", "destination": str(target), "bytes": received}

    def copy_object_safe(self, bucket, key, destination_bucket, destination_key):
        # Conditional PutObject avoids a check-then-write overwrite race.
        # Spool to disk so the upload body is seekable for SDK signing/retries.
        response = self.request("get_object", Bucket=bucket, Key=key)
        body = response["Body"]
        try:
            with tempfile.TemporaryFile() as stream:
                for chunk in body.iter_chunks(chunk_size=1024*1024):
                    checkpoint()
                    stream.write(chunk)
                stream.seek(0)
                metadata = {k: response[k] for k in ("ContentType", "Metadata", "CacheControl", "ContentEncoding", "ContentDisposition", "ContentLanguage") if k in response}
                self.request("put_object", Bucket=destination_bucket, Key=destination_key, Body=stream, IfNoneMatch="*", **metadata)
        finally:
            body.close()
        return {"copied": f"s3://{destination_bucket}/{destination_key}"}

    def instances(self) -> list[dict]:
        """Read-only EC2 inventory, bounded to 100 instances."""
        try:
            client = self.client("ec2")
            paginator = client.get_paginator("describe_instances")
            rows = []
            for page in paginator.paginate(PaginationConfig={"PageSize": 50}):
                for reservation in page.get("Reservations", []):
                    for inst in reservation.get("Instances", []):
                        name = next((t.get("Value", "") for t in inst.get("Tags", []) if t.get("Key") == "Name"), "")
                        rows.append({"id": inst.get("InstanceId"), "name": name,
                                     "state": inst.get("State", {}).get("Name", ""),
                                     "type": inst.get("InstanceType", ""),
                                     "private_ip": inst.get("PrivateIpAddress", "")})
                        if len(rows) >= 100:
                            return rows
            return rows
        except (BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound) as exc:
            raise safe_error(exc) from None
