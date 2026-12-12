"""One-shot raster loader, isolated from the interactive application."""
import asyncio
import subprocess
import sys
import json
import pickle
import tempfile
from pathlib import Path

from .cancellation import OperationStopped


def _child(connection, bucket, key, destination, local_path=None):
    try:
        import boto3
        from .service import Cloud
        from .preview import RasterCache, _load_scene
        region, endpoint, access, secret, token = connection
        session = boto3.Session(aws_access_key_id=access,
                                aws_secret_access_key=secret,
                                aws_session_token=token, region_name=region)
        cloud = Cloud(region=region, endpoint=endpoint, session=session)
        if local_path:
            cloud.download(bucket, key, local_path)
            scene, fetched = ("local", local_path), Path(local_path).stat().st_size
        else:
            scene, fetched = _load_scene(cloud, bucket, key, RasterCache())
        with open(destination, "wb") as stream:
            pickle.dump((True, scene, fetched), stream, protocol=5)
    except Exception as exc:
        with open(destination, "wb") as stream:
            pickle.dump((False, type(exc).__name__, 0), stream)


async def load_isolated(cloud, bucket, key, stopped, local_path=None):
    credentials = await asyncio.to_thread(cloud.session.get_credentials)
    if credentials is None:
        raise ValueError("No AWS credentials available")
    frozen = await asyncio.to_thread(credentials.get_frozen_credentials)
    if stopped.is_set():
        raise OperationStopped("Raster stopped")
    connection = (cloud.region or cloud.session.region_name, cloud.endpoint,
                  frozen.access_key, frozen.secret_key, frozen.token)
    with tempfile.TemporaryDirectory(prefix="platform-raster-") as directory:
        destination = str(Path(directory) / "scene")
        # No inherited terminal descriptors; credentials travel only over stdin.
        process = subprocess.Popen(
            [sys.executable, "-m", "platform_tui.aws.raster_process", destination],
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
