"""Bounded local previews using the authenticated S3 client."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

TEXT_LIMIT = 256 * 1024
RASTER_LIMIT = 32 * 1024 * 1024
LEXERS = {".json": "json", ".yaml": "yaml", ".yml": "yaml", ".cwl": "yaml",
          ".xml": "xml", ".html": "html", ".md": "markdown", ".csv": "text",
          ".txt": "text", ".log": "text", ".py": "python", ".sh": "bash"}

def read_bytes(cloud, bucket, key, limit):
    response = cloud.request("get_object", Bucket=bucket, Key=key, Range=f"bytes=0-{limit-1}")
    body = response["Body"]
    try:
        return body.read(limit)
    finally:
        body.close()

def preview(cloud, bucket, key, size):
    suffix = Path(key).suffix.lower()
    if suffix in LEXERS:
        data = read_bytes(cloud, bucket, key, TEXT_LIMIT)
        truncated = size is None or size > len(data)
        value = data.decode("utf-8", errors="replace")
        if suffix == ".json" and not truncated:
            try:
                value = json.dumps(json.loads(value), indent=2, ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        return {"text": value, "lexer": LEXERS[suffix], "note": "Partial preview (256 KiB maximum)" if truncated else "Text preview"}
    if suffix not in (".tif", ".tiff"):
        raise ValueError("No preview available for this file type")
    gdal = shutil.which("gdal_translate")
    if not gdal:
        raise ValueError("Raster preview requires system gdal_translate (optional)")
    if size is None or size > RASTER_LIMIT:
        raise ValueError("Raster exceeds 32 MiB safe local preview limit; large remote raster range reader is not implemented")
    data = read_bytes(cloud, bucket, key, RASTER_LIMIT)
    if len(data) != size:
        raise ValueError("Incomplete raster response")
    with tempfile.TemporaryDirectory(prefix="ptui-preview-") as directory:
        source = Path(directory) / "source.tif"
        output = Path(directory) / "preview.xyz"
        source.write_bytes(data)
        import os
        env = dict(os.environ, GDAL_CACHEMAX="32", GDAL_NUM_THREADS="1", GDAL_PAM_ENABLED="NO")
        result = subprocess.run([gdal, "-q", "-b", "1", "-outsize", "64", "32", "-r", "nearest", "-of", "XYZ", str(source), str(output)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if result.returncode:
            raise ValueError("Local GDAL raster preview failed")
        values = [float(line.split()[2]) for line in output.read_text().splitlines() if len(line.split()) >= 3]
        import math
        finite = [v for v in values if math.isfinite(v)]
        lo, hi = (min(finite), max(finite)) if finite else (0, 0)
        ramp = " .:-=+*#%@"
        pixels = [ramp[int((v-lo)/(hi-lo)*9)] if math.isfinite(v) and hi > lo else " " for v in values]
        return {"text": "\n".join("".join(pixels[i:i+64]) for i in range(0,len(pixels),64)), "lexer": "text", "note": "Local band 1 grayscale sample; 64 x 32; NoData not masked"}
