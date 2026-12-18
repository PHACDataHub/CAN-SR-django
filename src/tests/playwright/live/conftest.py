import pytest


@pytest.fixture
def server_url(live_server, settings):
    """Use committed test data and a threaded server for overlapping requests."""
    settings.ENABLE_HTMX_POLLING = False
    return live_server.url
