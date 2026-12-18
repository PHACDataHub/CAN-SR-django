import pytest

from tests.playwright.browser_actions import Browser, Element


@pytest.fixture
def driver(page):
    return Browser(page)


@pytest.fixture
def save_screenshot(save_screenshot):
    def save(driver, snapshot_name, element=None, *, preserve_focus=False):
        if not preserve_focus:
            driver.page.evaluate("document.activeElement?.blur()")
        if element is None:
            driver.page.evaluate(
                "window.scrollTo({top: 0, behavior: 'instant'})"
            )
            return save_screenshot(snapshot_name)
        if isinstance(element, Element):
            element = element.handle
        return save_screenshot(snapshot_name, element=element)

    return save
