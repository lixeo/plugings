"""A separate test entry point with a fixed, local HTML file."""
import asyncio
import functools
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gemini_web import GeminiWeb, OrcaBrowser
from server import serve


class FixtureBrowser(OrcaBrowser):
    start_url = (ROOT / "tests" / "fixture.html").as_uri()

    def __init__(self):
        super().__init__()
        self.pages = []

    async def create(self):
        page = await super().create()
        self.pages.append(page)
        return page


async def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--native":
        import server
        from native_task import dispatch
        from test_native_task import TaskFixture
        fixture = TaskFixture()
        server.dispatch = functools.partial(dispatch, driver_factory=lambda: fixture, wait_seconds=0)
        await serve(GeminiWeb(directory=Path(sys.argv[2])), shared=True)
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--desktop":
        # Only this test executable takes a fixture directory or injects a desktop.
        import server
        from desktop_task import run_task
        from test_desktop import DesktopFixture
        server.desktop_call = functools.partial(run_task, ui=DesktopFixture(), interval=.001)
        await serve(GeminiWeb(directory=Path(sys.argv[2])), shared=True)
        return
    browser = FixtureBrowser()
    with tempfile.TemporaryDirectory() as directory:
        try:
            await serve(GeminiWeb(browser, Path(directory), ready_timeout=8, answer_timeout=12))
        finally:
            for page in browser.pages:
                await browser.command("tab", "close", "--page", page)


if __name__ == "__main__":
    asyncio.run(main())
