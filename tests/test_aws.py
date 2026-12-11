from datetime import datetime, timezone

import pytest

from platform_tui.aws import Cloud, check_endpoint


class FakeS3:
    def list_buckets(self):
        return {"Buckets": [{"Name": "results", "CreationDate": datetime(2026, 1, 1, tzinfo=timezone.utc)}]}

    def list_objects_v2(self, **kw):
        assert kw["Delimiter"] == "/"
        assert kw["MaxKeys"] == 200
        return {"CommonPrefixes": [{"Prefix": "run/"}], "Contents": [
            {"Key": "data.tif", "Size": 100}, {"Key": kw["Prefix"], "Size": 0}
        ], "NextContinuationToken": "next"}

    def head_object(self, **kw):
        assert kw == {"Bucket": "results", "Key": "data.tif"}
        return {"ContentLength": 100, "ContentType": "image/tiff", "VersionId": "v1"}

    def list_object_versions(self, **kw):
        return {"Versions": [{"Key": "data.tif", "VersionId": "v1", "IsLatest": True},
                             {"Key": "other", "VersionId": "v2"}]}


class FakeSTS:
    def get_caller_identity(self):
        return {"Account": "123", "Arn": "arn:aws:iam::123:user/test", "UserId": "test"}


class FakeEC2:
    def get_paginator(self, operation):
        assert operation == "describe_instances"
        return self

    def paginate(self, **kw):
        yield {"Reservations": [{"Instances": [{
            "InstanceId": "i-123", "InstanceType": "t3.micro",
            "State": {"Name": "running"}, "Tags": [{"Key": "Name", "Value": "worker"}]
        }]}]}


class FakeSession:
    region_name = "eu-west-1"

    def client(self, service, **kw):
        assert not kw
        return {"s3": FakeS3(), "sts": FakeSTS(), "ec2": FakeEC2()}[service]


def test_s3_browse_and_inspect():
    cloud = Cloud(session=FakeSession())
    assert cloud.buckets()[0]["name"] == "results"
    page = cloud.objects("results")
    assert page["folders"] == ["run/"]
    assert page["objects"][0]["key"] == "data.tif"
    assert page["next_token"] == "next"
    assert cloud.object_details("results", "data.tif")["ContentLength"] == 100
    assert len(cloud.versions("results", "data.tif")) == 1


def test_aws_services():
    cloud = Cloud(session=FakeSession())
    assert cloud.identity()["account"] == "123"
    assert cloud.instances()[0]["name"] == "worker"


@pytest.mark.parametrize("endpoint", ["http://s3.example.com", "https://user:pass@s3.example.com",
                                       "https://s3.example.com/path", "not-a-url"])
def test_endpoint_rejected(endpoint):
    with pytest.raises(ValueError):
        check_endpoint(endpoint)


def test_local_endpoint_allowed():
    assert check_endpoint("http://localhost:9000") == "http://localhost:9000"
