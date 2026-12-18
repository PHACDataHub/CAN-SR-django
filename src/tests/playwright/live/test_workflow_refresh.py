from threading import Event

from django.urls import reverse

import pytest
from playwright.sync_api import expect

from my_app.model_factories import (
    CitationFactory,
    CitationValidationFactory,
    L1ScreeningResultFactory,
    L2ScreeningResultFactory,
    ParameterExtractionResultFactory,
    ParameterHumanAnswerFactory,
)
from my_app.models import ScreeningResultStatus
from my_app.views.screening.l1.detail import L1CitationScreeningView
from my_app.views.screening.validation import CitationValidationView

REFRESH_COUNTER = """
() => {
    window.refreshRequests = 0;
    document.body.addEventListener('htmx:beforeRequest', event => {
        if (event.detail.elt.id === 'workflow-detail-component') {
            window.refreshRequests += 1;
        }
    });
}
"""


@pytest.mark.parametrize(
    "stage,route,factory",
    [
        ("l1", "l1_citation_detail", L1ScreeningResultFactory),
        ("l2", "l2_citation_detail", L2ScreeningResultFactory),
        (
            "parameter_extraction",
            "parameter_extraction_citation_detail",
            ParameterExtractionResultFactory,
        ),
    ],
    ids=["l1", "l2", "parameter-extraction"],
)
@pytest.mark.parametrize("polling", [True, False], ids=["polling", "manual"])
def test_detail_updates_preserve_pdf_and_open_form(
    page,
    admin_user,
    force_login,
    save_screenshot,
    settings,
    stage,
    route,
    factory,
    polling,
):
    settings.ENABLE_HTMX_POLLING = polling
    result = factory()
    citation = result.citation
    force_login(admin_user)
    page.clock.install()
    page.goto(reverse(route, args=[citation.dataset.review_id, citation.pk]))
    page.evaluate(
        """
        () => {
            document.getElementById('modal-slot').innerHTML =
                '<form><input id="unsaved-answer" value="Unsaved answer"></form>';
            window.originalInput = document.getElementById('unsaved-answer');
            window.originalPdf = document.getElementById('citation-pdf-pages');
            if (window.originalPdf) {
                const page = document.createElement('div');
                page.style.height = '300vh';
                window.originalPdf.append(page);
                window.originalPdf.parentElement.scrollTop = 300;
                const spacer = document.createElement('div');
                spacer.style.height = '120vh';
                document.body.append(spacer);
                const viewerBottom = document.getElementById('citation-pdf-viewer')
                    .getBoundingClientRect().bottom;
                window.scrollTo({top: window.scrollY + viewerBottom + 20, behavior: 'instant'});
                window.originalPageScroll = window.scrollY;
                document.body.addEventListener('htmx:beforeSwap', () => {
                    window.scrollTo({top: 0, behavior: 'instant'});
                }, {once: true});
            }
        }
    """
    )
    result.status = ScreeningResultStatus.COMPLETED
    result.explanation = "Worker finished this result"
    result.save()
    if stage == "parameter_extraction":
        ParameterHumanAnswerFactory(
            citation=citation, question=result.question
        )
    else:
        CitationValidationFactory(citation=citation, stage=stage)

    if polling:
        page.clock.fast_forward(5500)
    else:
        page.locator("#refresh-button").evaluate("(button) => button.click()")
    expect(page.locator("#workflow-detail-component")).to_contain_text(
        "Worker finished this result"
    )
    expect(
        page.get_by_role("progressbar", name="Total citations:")
    ).to_have_attribute("aria-valuenow", "100")
    if stage != "l1":
        page.wait_for_function("window.scrollY === window.originalPageScroll")
        assert page.evaluate("window.originalPageScroll") > 0
        assert (
            page.evaluate("window.originalPdf.parentElement.scrollTop") == 300
        )
    assert page.evaluate(
        """
        () => window.originalPdf === document.getElementById('citation-pdf-pages')
            && window.originalInput === document.getElementById('unsaved-answer')
    """
    )
    expect(page.locator("#unsaved-answer")).to_have_value("Unsaved answer")
    save_screenshot("refreshed-detail")


def test_hidden_tab_skips_timer_but_manual_refresh_works(
    page, admin_user, force_login, settings
):
    settings.ENABLE_HTMX_POLLING = True
    result = L1ScreeningResultFactory()
    citation = result.citation
    force_login(admin_user)
    page.clock.install()
    page.add_init_script(
        "Object.defineProperty(document, 'hidden', {value: true});"
    )
    page.goto(
        reverse(
            "l1_citation_detail",
            args=[citation.dataset.review_id, citation.pk],
        )
    )
    page.evaluate(REFRESH_COUNTER)
    page.clock.fast_forward(5500)
    assert page.evaluate("window.refreshRequests") == 0
    page.locator("#refresh-button").click()
    page.wait_for_function("window.refreshRequests === 1")


@pytest.mark.parametrize("in_modal", [False, True], ids=["inline", "modal"])
def test_actions_cancel_stale_refreshes_and_block_new_polls(
    page, admin_user, force_login, save_screenshot, monkeypatch, in_modal
):
    citation = CitationFactory()
    if in_modal:
        CitationValidationFactory(
            citation=citation, decision="out", ai_decision=None
        )
    force_login(admin_user)
    refresh_started = Event()
    release_refresh = Event()
    action_started = Event()
    release_action = Event()
    refresh_released = Event()
    render_response = L1CitationScreeningView.render_to_response
    validate = CitationValidationView.post

    def delayed_refresh(view, *args, **kwargs):
        response = render_response(view, *args, **kwargs)
        if (
            view.request.headers.get("HX-Target")
            == "workflow-detail-component"
        ):
            response.render()
            refresh_started.set()
            release_refresh.wait(15)
            refresh_released.set()
        return response

    def delayed_action(view, *args, **kwargs):
        action_started.set()
        release_action.wait(15)
        return validate(view, *args, **kwargs)

    monkeypatch.setattr(
        L1CitationScreeningView, "render_to_response", delayed_refresh
    )
    monkeypatch.setattr(CitationValidationView, "post", delayed_action)
    page.goto(
        reverse(
            "l1_citation_detail",
            args=[citation.dataset.review_id, citation.pk],
        )
    )
    page.evaluate(REFRESH_COUNTER)
    validation = page.locator("#citation-validation")
    action = validation.locator('button[value="in"]')
    if in_modal:
        validation.locator("button[hx-get]").click()
        modal = page.locator("#edit-citation-validation")
        modal.locator('select[name="decision"]').select_option("in")
        action = modal.locator('button[type="submit"]')

    try:
        page.evaluate("htmx.trigger('#refresh-button', 'click')")
        assert refresh_started.wait(5)
        with page.expect_event(
            "requestfailed",
            predicate=lambda request: request.headers.get("hx-target")
            == "workflow-detail-component",
        ):
            action.click()
        assert action_started.wait(5)
        page.evaluate("htmx.trigger('#refresh-button', 'click')")
        assert page.evaluate("window.refreshRequests") == 1

        release_action.set()
        decision = "Human screening decision: Screen in"
        expect(validation).to_contain_text(decision)
        release_refresh.set()
        assert refresh_released.wait(5)
        expect(validation).to_contain_text(decision)
        save_screenshot("validation-after-refresh")
    finally:
        release_refresh.set()
        release_action.set()
