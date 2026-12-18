import re
from pathlib import Path
from urllib.parse import urlsplit

from django.test import override_settings
from django.urls import reverse

import pytest
from playwright.sync_api import expect

from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    DocumentFactory,
    L2ScreeningResultFactory,
    ReviewFactory,
)
from my_app.models import ScreeningResultStatus
from tests.playwright.browser_actions import By
from tests.playwright.browser_actions import Conditions as ec
from tests.playwright.browser_actions import WebDriverWait, scroll_into_view


def click_refresh(driver):
    click_button(driver, "refresh-button")


def click_button(driver, button_id):
    button = driver.find_element(By.ID, button_id)
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
        button,
    )
    button.click()


@pytest.mark.parametrize("stage", ["l1", "l2"])
def test_list_refresh_keeps_applied_filters_until_submit(
    page, admin_user, force_login, stage
):
    review = ReviewFactory()
    dataset = CitationDatasetFactory(review=review)
    CitationFactory.create_batch(11, dataset=dataset, title="Alpha citation")
    CitationFactory(dataset=dataset, title="Beta citation")
    if stage == "l1":
        url = reverse("l1_citations_list", args=[review.id])
    else:
        url = reverse("l2_citations_list", args=[review.id])
    force_login(admin_user)

    def refresh():
        with page.expect_response(
            lambda response: response.request.headers.get("hx-request")
            == "true"
        ) as refreshed:
            page.locator("#refresh-button").click()
        assert refreshed.value.ok
        expect(page.locator("#refresh-button")).to_be_enabled()

    page.goto(url + "?page=2&search=Alpha&screening=unanswered")
    filters = page.locator("#screening-filters")
    autocomplete = filters.locator("[data-autocomplete-multiselect]").first
    search = filters.locator('[name="search"]')
    rows = page.locator(".citation-item")
    pagination = page.locator("#page_x_of_y")
    original_filters = filters.element_handle()
    original_autocomplete = autocomplete.element_handle()

    search.fill("Beta")
    refresh()
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Alpha citation")
    expect(pagination).to_have_text("Page 2 of 2")
    expect(page).to_have_url(re.compile("search=Alpha"))
    expect(search).to_have_value("Beta")
    assert filters.evaluate(
        "(current, original) => current === original", original_filters
    )
    assert autocomplete.evaluate(
        "(current, original) => current === original", original_autocomplete
    )

    autocomplete.locator("[data-autocomplete-input]").click()
    page.get_by_role("option", name=re.compile("Not-validated")).click()
    expect(
        filters.locator('input[name="review"][value="unanswered"]')
    ).to_be_attached()
    assert "review=" not in page.url
    filters.evaluate("(form) => form.requestSubmit()")
    expect(page).to_have_url(re.compile("search=Beta"))
    expect(rows).to_contain_text("Beta citation")
    assert "review=unanswered" in page.url
    expect(pagination).to_have_text("Page 1 of 1")

    search.clear()
    refresh()
    expect(rows).to_contain_text("Beta citation")
    expect(page).to_have_url(re.compile("search=Beta"))
    filters.evaluate("(form) => form.requestSubmit()")
    expect(rows).to_have_count(10)
    assert "search=Beta" not in urlsplit(page.url).query


def test_pdf_evidence_updates_without_replacing_canvas(
    live_server, driver, admin_user, force_login
):
    result = L2ScreeningResultFactory(citation__document=DocumentFactory())
    citation = result.citation
    force_login(admin_user)
    with override_settings(ENABLE_HTMX_POLLING=False):
        # Load the viewer below with the stub so only one instance handles refreshes.
        driver.execute_cdp_cmd("Network.enable", {})
        driver.execute_cdp_cmd(
            "Network.setBlockedURLs", {"urls": ["*/static/citation_pdf.js*"]}
        )
        try:
            driver.get(
                live_server.url
                + reverse(
                    "l2_citation_detail",
                    args=[citation.dataset.review_id, citation.id],
                )
            )
        finally:
            driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": []})
        driver.execute_script(
            """
            const {metadataUrl} = document.getElementById('l2-citation-data').dataset;
            window.metadataFetches = 0;
            window.updatedEvidence = false;
            window.settledRefreshes = 0;
            document.body.addEventListener('htmx:afterSettle', (event) => {
                if (event.detail.elt?.id === 'workflow-detail-component') {
                    window.settledRefreshes += 1;
                }
            });
            const originalFetch = window.fetch;
            window.fetch = async (url, ...args) => {
                if (url !== metadataUrl) return originalFetch(url, ...args);
                window.metadataFetches += 1;
                return new Response(JSON.stringify({
                    pages: [{width: 100, height: 100}],
                    highlights: window.updatedEvidence ? [{
                        page: 1, x: 10, y: 10, width: 20, height: 10,
                        evidence_type: 'sentence', evidence_index: 0
                    }] : []
                }), {status: 200});
            };
            window.testPdfjs = {
                GlobalWorkerOptions: {},
                getDocument: () => ({promise: Promise.resolve({
                    numPages: 1,
                    getPage: async () => ({
                        getViewport: ({scale}) => ({width: 100 * scale, height: 100 * scale}),
                        render: () => ({promise: Promise.resolve()})
                    })
                })})
            };
        """
        )
        viewer_source = (
            Path(__file__).parents[4] / "static/citation_pdf.js"
        ).read_text()
        driver.execute_script(
            viewer_source.replace(
                "import(PDFJS_URL)", "Promise.resolve(window.testPdfjs)"
            )
        )
        WebDriverWait(driver, 5).until(
            lambda browser: browser.find_elements(
                By.CSS_SELECTOR, "#citation-pdf-pages canvas"
            )
        )
        driver.execute_async_script("window.setTimeout(arguments[0], 250);")
        driver.execute_script(
            """
            window.originalCanvas = document.querySelector('#citation-pdf-pages canvas');
            window.updatedEvidence = true;
        """
        )
        result.status = ScreeningResultStatus.COMPLETED
        result.evidence_sentences = [0]
        result.save()
        click_refresh(driver)
        WebDriverWait(driver, 5).until(
            lambda browser: browser.find_elements(
                By.CSS_SELECTOR, ".citation-pdf-highlight"
            )
        )
        assert driver.execute_script("return window.metadataFetches") == 2
        assert driver.execute_script(
            "return window.originalCanvas === document.querySelector('#citation-pdf-pages canvas')"
        )
        click_refresh(driver)
        WebDriverWait(driver, 5).until(
            lambda browser: browser.execute_script(
                "return window.settledRefreshes"
            )
            == 2
        )
        assert driver.execute_script("return window.metadataFetches") == 2
        summary = driver.find_element(
            By.CSS_SELECTOR, ".question-panel summary"
        )
        scroll_into_view(driver, summary)
        summary.click()
        chip = driver.find_element(By.CSS_SELECTOR, ".evidence-chip")
        assert chip.text == "#0"
        assert chip.accessible_name == "Sentence 0"
        scroll_into_view(driver, chip)
        chip.click()
        assert driver.execute_script(
            "return document.activeElement.matches('.citation-pdf-highlight');"
        )
