"""Bounded, local rendering primitives for interactive GeoKit navigation."""
from collections import OrderedDict
from time import monotonic


class LatestRenderQueue:
    """One running render and one replaceable pending request.

    Cancelling asyncio.to_thread does not cancel its underlying work. Never
    queue another expensive render for each mouse event; drain only the latest.
    The queue is owned by the UI event loop, not accessed by renderer threads.
    """
    def __init__(self):
        self.pending = None
        self.running = False

    def offer(self, request):
        self.pending = request
        if self.running:
            return False
        self.running = True
        return True

    def clear(self):
        self.pending = None

    async def drain(self, render):
        try:
            while self.pending is not None:
                request, self.pending = self.pending, None
                await render(*request)
        finally:
            self.running = False


class RenderFrameCache:
    """Memory-only LRU of completed JPEGs. Never cache partial/missing tiles."""
    def __init__(self, max_frames=20, max_bytes=16*1024**2, ttl=120):
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self.ttl = ttl
        self.frames = OrderedDict()
        self.bytes = 0

    def clear(self):
        self.frames.clear()
        self.bytes = 0

    def get(self, key):
        data = self.frames.pop(key, None)
        if data is None:
            return None
        created, jpeg, state = data
        if monotonic()-created > self.ttl:
            self.bytes -= len(jpeg)
            return None
        self.frames[key] = data
        return jpeg, dict(state)

    def put(self, key, jpeg, state):
        if not state.get("settled") or state.get("dem_error"):
            return
        if state.get("terrain") and not state.get("ready"):
            return
        if len(jpeg) > self.max_bytes:
            return
        old = self.frames.pop(key, None)
        if old is not None:
            self.bytes -= len(old[1])
        self.frames[key] = (monotonic(), jpeg, dict(state))
        self.bytes += len(jpeg)
        while len(self.frames) > self.max_frames or self.bytes > self.max_bytes:
            _, (_, removed, _) = self.frames.popitem(last=False)
            self.bytes -= len(removed)
