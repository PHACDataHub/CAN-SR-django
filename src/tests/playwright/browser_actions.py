"""Playwright actions for migrating existing browser scenarios."""

import json
from time import monotonic
from types import SimpleNamespace

from playwright.sync_api import Error, TimeoutError

VIEWPORT_SIZE = (1280, 800)


class By:
    ID = "id"
    CLASS_NAME = "class"
    CSS_SELECTOR = "css selector"
    LINK_TEXT = "link"
    NAME = "name"
    TAG_NAME = "tag"
    XPATH = "xpath"


def selector(by, value):
    if by == By.ID:
        return f"[id={json.dumps(value)}]"
    if by == By.CLASS_NAME:
        return f"[class~={json.dumps(value)}]"
    if by == By.NAME:
        return f"[name={json.dumps(value)}]"
    if by == By.LINK_TEXT:
        return f"a >> text={json.dumps(value)}"
    if by == By.XPATH:
        return f"xpath={value}"
    return value


class Element:
    def __init__(self, handle):
        self.handle = handle

    def __eq__(self, other):
        return isinstance(other, Element) and self.handle.evaluate(
            "(element, other) => element === other", other.handle
        )

    @property
    def text(self):
        return self.handle.inner_text().strip()

    @property
    def rect(self):
        return self.handle.bounding_box()

    @property
    def accessible_name(self):
        return self.get_attribute("aria-label") or self.text

    def find_elements(self, by, value):
        return [
            Element(handle)
            for handle in self.handle.query_selector_all(selector(by, value))
        ]

    def find_element(self, by, value):
        handle = self.handle.query_selector(selector(by, value))
        if handle is None:
            raise MissingElement(f"Missing descendant {(by, value)}")
        return Element(handle)

    def get_attribute(self, name):
        if name in {"value", "href"}:
            return self.get_property(name)
        if name in {"checked", "disabled", "open", "selected"}:
            return "true" if self.get_property(name) else None
        return self.handle.get_attribute(name)

    def get_property(self, name):
        return self.handle.evaluate("(element, name) => element[name]", name)

    def click(self):
        self.handle.click(timeout=5000)

    def clear(self):
        self.handle.fill("")

    def send_keys(self, value):
        if value == Keys.ESCAPE:
            self.handle.press("Escape")
        elif self.get_attribute("type") == "file":
            self.handle.set_input_files(value)
        else:
            self.handle.fill(str(self.get_property("value") or "") + value)

    def is_displayed(self):
        return self.handle.is_visible()

    def is_selected(self):
        return self.handle.is_checked()

    def is_enabled(self):
        return self.handle.is_enabled()


class Browser:
    def __init__(self, page):
        self.page = page
        self.cdp = None

    @property
    def switch_to(self):
        active = self.page.evaluate_handle(
            "document.activeElement"
        ).as_element()
        return SimpleNamespace(active_element=Element(active))

    @property
    def current_url(self):
        return self.page.url

    @property
    def title(self):
        return self.page.title()

    def get(self, url):
        self.page.goto(url)

    def refresh(self):
        self.page.reload()

    def delete_all_cookies(self):
        self.page.context.clear_cookies()

    def find_elements(self, by, value):
        return [
            Element(handle)
            for handle in self.page.query_selector_all(selector(by, value))
        ]

    def find_element(self, by, value):
        handle = self.page.query_selector(selector(by, value))
        if handle is None:
            raise MissingElement(
                f"Missing element {(by, value)} at {self.page.url}"
            )
        return Element(handle)

    def execute_script(self, script, *elements):
        return self.page.evaluate(
            f"(args) => (function () {{ {script}\n }}).apply(null, args)",
            [
                element.handle if isinstance(element, Element) else element
                for element in elements
            ],
        )

    def execute_async_script(self, script):
        return self.page.evaluate(
            f"() => new Promise(resolve => (function () {{ {script} }})(resolve))"
        )

    def set_window_size(self, width, height):
        self.page.set_viewport_size({"width": width, "height": height})

    def execute_cdp_cmd(self, method, params):
        if self.cdp is None:
            self.cdp = self.page.context.new_cdp_session(self.page)
        return self.cdp.send(method, params)


class MissingElement(AssertionError):
    pass


class WebDriverWait:
    def __init__(self, browser, timeout, ignored_exceptions=()):
        self.browser = browser
        self.timeout = timeout
        self.ignored_exceptions = (MissingElement, *ignored_exceptions)

    def until(self, predicate):
        deadline = monotonic() + self.timeout
        while True:
            try:
                result = predicate(self.browser)
                if result:
                    return result
            except self.ignored_exceptions:
                pass
            if monotonic() >= deadline:
                raise TimeoutError(
                    f"Condition did not pass at {self.browser.current_url}"
                )
            self.browser.page.wait_for_timeout(50)


def visible(element):
    if element.is_displayed():
        return element
    return False


class Conditions:
    @staticmethod
    def presence_of_element_located(location):
        return lambda browser: browser.find_element(*location)

    @staticmethod
    def visibility_of_element_located(location):
        return lambda browser: visible(browser.find_element(*location))

    @staticmethod
    def visibility_of_all_elements_located(location):
        def check(browser):
            elements = browser.find_elements(*location)
            if all(element.is_displayed() for element in elements):
                return elements
            return False

        return check

    @staticmethod
    def element_to_be_clickable(location):
        def check(browser):
            element = browser.find_element(*location)
            if element.is_enabled():
                return visible(element)
            return False

        return check

    @staticmethod
    def invisibility_of_element_located(location):
        return lambda browser: not any(
            element.is_displayed()
            for element in browser.find_elements(*location)
        )

    @staticmethod
    def invisibility_of_element(element):
        return lambda browser: not element.is_displayed()

    @staticmethod
    def staleness_of(element):
        return lambda browser: not element.get_property("isConnected")

    @staticmethod
    def text_to_be_present_in_element(location, text):
        return lambda browser: text in browser.find_element(*location).text

    @staticmethod
    def url_to_be(url):
        return lambda browser: browser.current_url == url

    @staticmethod
    def url_changes(url):
        return lambda browser: browser.current_url != url

    @staticmethod
    def url_contains(text):
        return lambda browser: text in browser.current_url


class Select:
    def __init__(self, element):
        self.element = element

    def select_by_value(self, value):
        self.element.handle.select_option(value)


class Keys:
    ESCAPE = "Escape"


def scroll_into_view(browser, element):
    element.handle.evaluate(
        "(element) => element.scrollIntoView({block: 'center', behavior: 'instant'})"
    )


def set_viewport(browser):
    browser.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
    browser.set_window_size(*VIEWPORT_SIZE)
