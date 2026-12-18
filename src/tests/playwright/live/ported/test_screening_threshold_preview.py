from unittest.mock import patch

from django.urls import reverse

from playwright.sync_api import expect

from tests.my_app.test_screening_threshold_preview import (
    create_threshold_preview_review,
)


def test_threshold_preview_screenshots(
    live_server,
    page,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    settings,
):
    settings.ENABLE_HTMX_POLLING = False
    page.set_viewport_size({"width": 1280, "height": 1100})
    review = create_threshold_preview_review()
    force_login(admin_user)
    path = reverse("l1_citations_list", args=[review.pk])
    page.goto(f"{live_server.url}{path}")
    page.locator("#l1-screening-progress-panel").get_by_role(
        "link", name="Workload reduction"
    ).click()

    form = page.locator("form").filter(
        has=page.get_by_role("button", name="Preview thresholds")
    )
    apply = form.get_by_role("button", name="Preview thresholds")
    review_confidence = form.locator("[name=confidence]")
    first_question = form.locator("[name=questions-0-confidence]")
    second_question = form.locator("[name=questions-1-confidence]")
    results = page.locator("#ambiguous-citations")

    expect(review_confidence).to_have_value("0.7")
    expect(second_question).to_have_value("0.75")
    stripe = form.locator(".bg-light").filter(
        has=page.locator("[name=questions-0-confidence]")
    )
    expect(stripe).to_have_css("background-color", "rgb(248, 249, 250)")
    assert save_screenshot(driver, "before-applying").is_file()

    review_confidence.fill("")
    second_question.fill("")
    apply.click()
    expect(review_confidence).to_have_value("")
    expect(first_question).to_have_value("")
    expect(second_question).to_have_value("")
    expect(results.locator("tbody tr")).to_have_count(5)
    assert save_screenshot(driver, "blank-thresholds").is_file()

    review_confidence.fill("0.8")
    second_question.fill("0.92")
    apply.click()
    expect(results.locator("tbody tr")).to_have_count(3)
    expect(second_question).to_have_value("0.92")
    assert save_screenshot(driver, "new-thresholds").is_file()

    with patch(
        "my_app.views.screening.threshold_preview.ThresholdPreviewView.paginate_by",
        1,
    ):
        page.reload()
        expect(results.locator("tbody tr")).to_have_count(1)
        results.get_by_role("link", name="Next").click()
        expect(results.get_by_text("Page 2 of 3")).to_be_visible()
        expect(results).to_be_focused()
        expect(second_question).to_have_value("0.92")
        assert save_screenshot(
            driver, "pagination", element=results, preserve_focus=True
        ).is_file()

    form.get_by_role("link", name="Reset").click()
    expect(review_confidence).to_have_value("0.7")
    expect(second_question).to_have_value("0.75")
