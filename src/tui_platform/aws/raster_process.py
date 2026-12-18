"""One-shot raster loader, isolated from the interactive application."""
import asyncio
import subprocess
import sys
import json
import pickle
import tempfile
import os
import hashlib
import shutil
from pathlib import Path

from .cancellation import OperationStopped


def _copy_to(path, stream):
    with open(path, "rb") as source:
        shutil.copyfileobj(source, stream)

def _atomic_cache(path, writer):
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            name = stream.name
            writer(stream)
        os.replace(name, path)
    except OSError:
        pass  # Cache failure must not prevent displaying the raster.
    finally:
        if name and os.path.exists(name):
            os.unlink(name)

def _prune_cache(root, current):
    try:
        files = [(p.stat().st_mtime, p.stat().st_size, p) for p in root.iterdir()
                 if p.suffix in (".npz", ".tif") and p.is_file()]
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files):
            if total <= 4*1024**3:
                break
            if path != current:
                path.unlink(missing_ok=True)
                total -= size
        current.touch(exist_ok=True) if current.exists() else None
    except OSError:
        pass

def _child(connection, bucket, key, destination, local_path=None):
    stage = "initializing raster loader"
    try:
        import boto3
        from .service import Cloud
        region, endpoint, access, secret, token = connection
        session = boto3.Session(aws_access_key_id=access,
                                aws_secret_access_key=secret,
                                aws_session_token=token, region_name=region)
        cloud = Cloud(region=region, endpoint=endpoint, session=session)
        # Validate remote identity with HEAD, but avoid GET on a cache hit.
        stage = "reading object metadata"
        meta = cloud.request("head_object", Bucket=bucket, Key=key)
        identity = [region, endpoint, access, bucket, key, meta.get("ETag"),
                    meta.get("VersionId"), meta["ContentLength"]]
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        root = Path(os.environ.get("TUI_PLATFORM_RASTER_CACHE",
                    str(Path(os.environ.get("XDG_CACHE_HOME", str(Path.home()/".cache")))/"tui-platform"/"rasters")))
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Identity directory prevents collisions between buckets, versions and accounts.
        directory = root / digest
        directory.mkdir(mode=0o700, exist_ok=True)
        cached = directory / (Path(key).stem + "_rendered.tif")
        stage = "opening local cache and importing Rasterio"
        import rasterio
        from rasterio.shutil import copy as rio_copy
        fetched = 0
        valid = False
        if cached.is_file():
            try:
                with rasterio.open(cached) as src:
                    valid = src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"
            except rasterio.errors.RasterioError:
                pass
        if not valid:
            with tempfile.TemporaryDirectory(prefix="cog-", dir=directory) as work:
                original = Path(work) / "source.tif"
                output = Path(work) / "output.tif"
                stage = "downloading original raster"
                cloud.download(bucket, key, str(original))
                fetched = original.stat().st_size
                if fetched != meta["ContentLength"]:
                    raise ValueError("Incomplete raster download")
                stage = "building local COG"
                with rasterio.Env(GDAL_CACHEMAX=128*1024**2, GDAL_NUM_THREADS="1"):
                    rio_copy(str(original), str(output), driver="COG",
                             COMPRESS="DEFLATE", BLOCKSIZE=512,
                             OVERVIEW_RESAMPLING="NEAREST", BIGTIFF="IF_SAFER")
                with rasterio.open(output) as src:
                    if src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") != "COG":
                        raise ValueError("COG conversion failed")
                os.replace(output, cached)
        stage = "finalizing cached raster"
        if local_path:
            shutil.copyfile(cached, local_path)
            scene = ("local", local_path)
        else:
            scene = ("local", str(cached))
        cached.touch()
        with open(destination, "wb") as stream:
            pickle.dump((True, scene, fetched), stream, protocol=5)
    except Exception as exc:
        with open(destination, "wb") as stream:
            pickle.dump((False, f"{stage}: {type(exc).__name__}", 0), stream)


async def load_isolated(cloud, bucket, key, stopped, local_path=None):
    credentials = await asyncio.to_thread(cloud.session.get_credentials)
    if credentials is None:
        raise ValueError("No AWS credentials available")
    frozen = await asyncio.to_thread(credentials.get_frozen_credentials)
    if stopped.is_set():
        raise OperationStopped("Raster stopped")
    connection = (cloud.region or cloud.session.region_name, cloud.endpoint,
                  frozen.access_key, frozen.secret_key, frozen.token)
    with tempfile.TemporaryDirectory(prefix="raster-platform-") as directory:
        destination = str(Path(directory) / "scene")
        # No inherited terminal descriptors; credentials travel only over stdin.
        process = subprocess.Popen(
            [sys.executable, "-m", "tui_platform.aws.raster_process", destination],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        try:
            payload = json.dumps([connection, bucket, key, local_path]).encode("utf-8")
            process.stdin.write(payload)
            process.stdin.close()
            while process.poll() is None:
                if stopped.is_set():
                    raise OperationStopped("Raster stopped")
                await asyncio.sleep(.05)
            if stopped.is_set():
                raise OperationStopped("Raster stopped")
            if process.returncode != 0:
                raise ValueError(f"Raster loader exited unexpectedly ({process.returncode})")
            def read_result():
                with open(destination, "rb") as stream:
                    return pickle.load(stream)
            ok, scene, fetched = await asyncio.to_thread(read_result)
            if stopped.is_set():
                raise OperationStopped("Raster stopped")
            if not ok:
                raise ValueError("Raster loader failed: " + scene)
            return scene, fetched
        finally:
            if process.poll() is None:
                process.kill()
            await asyncio.to_thread(process.wait)
            if process.stdin and not process.stdin.closed:
                process.stdin.close()


if __name__ == "__main__":
    connection, bucket, key, local_path = json.load(sys.stdin)
    _child(connection, bucket, key, sys.argv[1], local_path)
