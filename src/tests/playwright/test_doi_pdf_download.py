from django.urls import reverse

import pytest
from playwright.sync_api import expect

from my_app.model_factories import CitationFactory, DocumentFactory
from my_app.models import Citation, PdfFromDOIRequest
from my_app.services.doi_pdf_service import QueueDoiPdfService

PDFJS_STUB = """
export const GlobalWorkerOptions = {};
export function getDocument() {
    return {promise: Promise.resolve({
        numPages: 1,
        getPage: async () => ({
            getViewport: ({scale}) => ({width: 100 * scale, height: 100 * scale}),
            render: () => ({promise: Promise.resolve()})
        })
    })};
}
"""


@pytest.mark.parametrize(
    "route_name",
    ["l2_citation_detail", "parameter_extraction_citation_detail"],
)
def test_download_states_and_pdf_viewer_refresh(
    page,
    admin_user,
    force_login,
    save_screenshot,
    settings,
    monkeypatch,
    route_name,
):
    settings.UNPAYWALL_EMAIL = "test@example.com"
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    }
    monkeypatch.setattr(
        QueueDoiPdfService, "enqueue", lambda *args, **kwargs: None
    )
    page.route(
        "https://cdn.jsdelivr.net/npm/pdfjs-dist@*/build/pdf.mjs",
        lambda route: route.fulfill(
            content_type="text/javascript",
            headers={"Access-Control-Allow-Origin": "*"},
            body=PDFJS_STUB,
        ),
    )
    citation = CitationFactory(doi="10.1234/example")
    force_login(admin_user)
    page.goto(
        reverse(route_name, args=[citation.dataset.review_id, citation.pk])
    )
    page.evaluate(
        "() => window.originalPdfPages = document.getElementById('citation-pdf-pages')"
    )

    control = page.locator(f"#doi-pdf-download-control-{citation.pk}")
    refresh = page.locator("#refresh-button")
    control.get_by_role("button").click()
    expect(control).to_contain_text("PDF download in progress")
    save_screenshot("download-in-progress")

    result = PdfFromDOIRequest.objects.get(citation=citation)
    result.status = result.Status.FAILED
    result.save()
    refresh.click()
    expect(control).to_contain_text("PDF download failed")
    save_screenshot("download-failed")

    control.get_by_role("button").click()
    expect(control).to_contain_text("PDF download in progress")
    document = DocumentFactory()
    Citation.objects.filter(pk=citation.pk).update(document=document)
    result.refresh_from_db()
    result.status = result.Status.FULFILLED
    result.save()
    refresh.click()

    expect(page.locator("#citation-pdf-pages canvas")).to_be_visible()
    expect(control).to_have_text("")
    expect(page.locator("#citation-pdf-status")).to_have_text("1 page")
    assert page.evaluate(
        "() => window.originalPdfPages === document.getElementById('citation-pdf-pages')"
    )
    save_screenshot("viewer")
