import re
from pathlib import Path
from threading import Thread

from django.conf import settings
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.handlers.wsgi import WSGIHandler
from django.core.servers.basehttp import WSGIServer
from django.db import connections
from django.test import Client
from django.test.testcases import QuietWSGIRequestHandler, _MediaFilesHandler

import pytest

SCREENSHOT_DIR = (
    Path(__file__).resolve().parents[3] / "test-results" / "playwright"
)


def pytest_collection_modifyitems(items):
    for item in items:
        if item.path.is_relative_to(Path(__file__).parent):
            item.add_marker(pytest.mark.playwright)


@pytest.fixture
def server_url(db, settings, monkeypatch):
    settings.ENABLE_HTMX_POLLING = False
    connection = connections["default"]

    # Request cleanup must leave pytest's enclosing transaction open.
    monkeypatch.setattr(
        connection, "close_if_unusable_or_obsolete", lambda: None
    )
    app = StaticFilesHandler(_MediaFilesHandler(WSGIHandler()))

    def handle_request(environ, start_response):
        connections["default"] = connection
        return app(environ, start_response)

    # Process requests serially since they share a connection and savepoint stack.
    with WSGIServer(("127.0.0.1", 0), QuietWSGIRequestHandler) as server:
        server.set_app(handle_request)
        connection.inc_thread_sharing()
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
            connection.dec_thread_sharing()


@pytest.fixture
def browser(server_url, monkeypatch):
    from playwright.sync_api import sync_playwright

    # Playwright's sync API keeps an asyncio loop on the test thread. ORM calls
    # run synchronously between browser actions, and Django serves on its own thread.
    connection = connections["default"]
    monkeypatch.setenv("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        # Django uses a separate connection slot when an event loop is running.
        connections["default"] = connection
        try:
            yield browser
        finally:
            del connections["default"]
            browser.close()


@pytest.fixture
def page(browser, server_url):
    context = browser.new_context(
        base_url=server_url, viewport={"width": 1280, "height": 800}
    )
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.fixture
def force_login(page, server_url):
    def login(user):
        client = Client()
        client.force_login(user)
        page.context.add_cookies(
            [
                {
                    "name": settings.SESSION_COOKIE_NAME,
                    "value": client.cookies[
                        settings.SESSION_COOKIE_NAME
                    ].value,
                    "url": server_url,
                }
            ]
        )

    return login


@pytest.fixture
def save_screenshot(page, request):
    component = request.node.path.stem.removeprefix("test_")
    case, _, variant = request.node.name.removeprefix("test_").partition("[")
    tags = [component, case, variant.rstrip("]")]

    def save(name, *, element=None):
        filename = "".join(
            f"[{re.sub(r'[^\w.-]+', '-', tag).replace('_', '-').strip('-')}]"
            for tag in [*tags, name]
            if tag
        )
        path = SCREENSHOT_DIR / f"{filename}.png"
        target = page if element is None else element
        target.screenshot(path=path, animations="disabled")
        return path

    return save
