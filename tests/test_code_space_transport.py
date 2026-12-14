"""Code Space keyboard, drag, screencast and fallbacks stay responsive."""
import asyncio
import base64
import io

from PIL import Image

from tui_platform.code_space_transport import CDPFrameStream, InputDispatcher, decode_frame


class FakeKeyboard:
    def __init__(self, actions):
        self.actions = actions

    async def insert_text(self, text):
        self.actions.append(("text", text))
        await asyncio.sleep(.001)

    async def press(self, key):
        self.actions.append(("key", key))


class FakeMouse:
    def __init__(self, actions):
        self.actions = actions

    async def move(self, x, y):
        self.actions.append(("move", (x, y)))

    async def down(self, button):
        self.actions.append(("down", button))

    async def up(self, button):
        self.actions.append(("up", button))

    async def wheel(self, x, y):
        self.actions.append(("wheel", (x, y)))


class FakePage:
    def __init__(self):
        self.actions = []
        self.keyboard = FakeKeyboard(self.actions)
        self.mouse = FakeMouse(self.actions)
        self.context = self
        self.session = FakeSession()

    async def new_cdp_session(self, page):
        assert page is self
        return self.session


class FakeSession:
    def __init__(self):
        self.callback = None
        self.commands = []
        self.detached = False

    def on(self, name, callback):
        assert name == "Page.screencastFrame"
        self.callback = callback

    async def send(self, name, params=None):
        self.commands.append((name, params))
        await asyncio.sleep(0)

    async def detach(self):
        self.detached = True


def test_input_dispatcher_never_drops_keys_or_drag_release():
    async def scenario():
        page = FakePage()
        updates = []
        dispatch = InputDispatcher(page, lambda kind: updates.append(kind))
        for letter in "hello":
            dispatch.send("text", letter)
        dispatch.send("key", "Control+s")
        dispatch.send("down", ((1, 2), "left"))
        for x in range(100):
            dispatch.move((x, 20))
        dispatch.send("up", ((99, 20), "left"))
        dispatch.send("wheel", ((99, 20), 125))
        await asyncio.sleep(.15)
        await dispatch.close()
        actions = page.actions
        assert "".join(item[1] for item in actions if item[0] == "text") == "hello"
        assert ("key", "Control+s") in actions
        assert ("down", "left") in actions
        assert ("up", "left") in actions
        assert actions.index(("down", "left")) < actions.index(("up", "left"))
        assert actions.index(("move", (99, 20))) < actions.index(("up", "left"))
        assert ("wheel", (0, 125)) in actions
        assert len(actions) < 20  # 100 pointer moves never create 100 RPCs.
        assert updates
    asyncio.run(scenario())


def test_chromium_screencast_acks_frames_even_if_consumer_overwrites():
    async def scenario():
        page = FakePage()
        seen = []
        stream = CDPFrameStream(page, lambda image: seen.append(image))
        assert await stream.start(900, 600)
        assert stream.started
        for seq in range(12):
            page.session.callback({"sessionId": seq, "data": str(seq)})
        await asyncio.sleep(.02)
        assert len(seen) == 12
        assert len([name for name, _ in page.session.commands
                    if name == "Page.screencastFrameAck"]) == 12
        await stream.stop()
        assert not stream.started
        page.session.callback({"sessionId": 99, "data": "hidden"})
        await asyncio.sleep(.01)
        assert seen[-1] == "11"
        assert await stream.start(1000, 700)
        await stream.close()
        assert page.session.detached
        assert not stream.started
    asyncio.run(scenario())


def test_jpeg_frame_decoder_fully_materializes_rgb_off_ui_thread():
    source = Image.new("RGB", (22, 18), (4, 20, 200))
    output = io.BytesIO()
    source.save(output, format="JPEG")
    image, digest = decode_frame(base64.b64encode(output.getvalue()).decode())
    assert image.size == (22, 18)
    assert image.mode == "RGB"
    assert len(digest) == 16


def test_editor_frame_pipeline_has_bounded_latest_frame_and_hidden_pause():
    from pathlib import Path
    root = Path(__file__).parents[1]
    source = (root / "src/tui_platform/code_server_view.py").read_text()
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    assert "asyncio.to_thread(decode_frame, encoded)" in source
    assert "self._latest_frame = encoded" in source
    assert "self._frame_ready.set()" in source
    assert "self._frame_stream.stop()" in source
    assert "self._stream_failed = True" in source
    assert "asyncio.create_task(self._capture_after_input())" in source
    # Legacy transport remains testable but is no longer mounted by Apps.
    assert "asyncio.to_thread(open_code_space, root)" in workspace
    assert 'from .code_server_view import EmbeddedCodeServer' not in workspace


def test_input_transport_recovers_after_transient_keyboard_failure():
    async def scenario():
        page = FakePage()
        original = page.keyboard.press
        attempts = 0

        async def flaky(key):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary browser connection issue")
            await original(key)

        page.keyboard.press = flaky
        dispatcher = InputDispatcher(page, lambda kind: None)
        dispatcher.send("key", "Control+p")
        dispatcher.send("text", "kept")
        dispatcher.send("key", "Enter")
        await asyncio.sleep(.08)
        await dispatcher.close()
        assert ("text", "kept") in page.actions
        assert ("key", "Enter") in page.actions
    asyncio.run(scenario())


def test_screencast_failure_is_reported_for_screenshot_fallback():
    async def scenario():
        page = FakePage()

        async def unsupported(name, params=None):
            if name == "Page.startScreencast":
                raise RuntimeError("CDP screencast unsupported")
            page.session.commands.append((name, params))

        page.session.send = unsupported
        stream = CDPFrameStream(page, lambda _image: None)
        assert not await stream.start(400, 200)
        assert not stream.started
        await stream.close()
        assert page.session.detached
    asyncio.run(scenario())
