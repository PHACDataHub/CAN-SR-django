"""After-only snapshots of critical review states on both screening details."""

from datetime import datetime, timezone
from unittest.mock import patch

from django.urls import reverse

import pytest
from selenium.webdriver.common.by import By

from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningQuestionOptionFactory,
    L1ScreeningResultFactory,
    L2ScreeningQuestionFactory,
    L2ScreeningQuestionOptionFactory,
    L2ScreeningResultFactory,
    ReviewFactory,
)
from my_app.models import (
    L1CriticalScreeningResult,
    L2CriticalScreeningResult,
    ScreeningResultStatus,
)
from tests.selenium.visual_comparison_utils import scroll_into_view


@pytest.fixture(autouse=True)
def fixed_snapshot_time(settings):
    settings.ENABLE_HTMX_POLLING = False
    with patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 1, 15, 15, 30, tzinfo=timezone.utc),
    ):
        yield


def _create_screening_results(
    critical_status, *, disagrees=False, critical_confidence=0.92
):
    review = ReviewFactory(
        title="Critical screening review",
        description="Deterministic visual test",
    )
    citation = CitationFactory(
        dataset=CitationDatasetFactory(review=review),
        order=1,
        title="Community health study",
        abstract="A study of community health outcomes.",
    )
    l1_question = L1ScreeningQuestionFactory(
        review=review, question_text="Is the citation relevant?"
    )
    l1_include = L1ScreeningQuestionOptionFactory(
        question=l1_question,
        option_text="Include",
        option_value="Relevant study",
    )
    l1_exclude = L1ScreeningQuestionOptionFactory(
        question=l1_question,
        option_text="Exclude",
        option_value="Not relevant",
    )
    l2_question = L2ScreeningQuestionFactory(
        review=review, question_text="Does the full text meet the criteria?"
    )
    l2_include = L2ScreeningQuestionOptionFactory(
        question=l2_question,
        option_text="Include",
        option_value="Meets criteria",
    )
    l2_exclude = L2ScreeningQuestionOptionFactory(
        question=l2_question,
        option_text="Exclude",
        option_value="Does not meet criteria",
    )
    l1_result = L1ScreeningResultFactory(
        citation=citation,
        question=l1_question,
        selected_option=l1_include,
        status=ScreeningResultStatus.COMPLETED,
        confidence=0.94,
        explanation="The abstract matches the review question.",
    )
    l2_result = L2ScreeningResultFactory(
        citation=citation,
        question=l2_question,
        selected_option=l2_include,
        status=ScreeningResultStatus.COMPLETED,
        confidence=0.94,
        explanation="The full text matches the review question.",
        evidence_sentences=[0],
    )
    confidence = None
    if critical_status == ScreeningResultStatus.COMPLETED:
        confidence = critical_confidence
    L1CriticalScreeningResult.objects.create(
        initial_result=l1_result,
        status=critical_status,
        selected_option=l1_exclude if disagrees else None,
        confidence=confidence,
    )
    L2CriticalScreeningResult.objects.create(
        initial_result=l2_result,
        status=critical_status,
        selected_option=l2_exclude if disagrees else None,
        confidence=confidence,
    )
    return review, citation


def _capture_detail_panels(
    live_server,
    driver,
    save_screenshot,
    review,
    citation,
    state,
    expected_text,
    expected_class=None,
    *,
    needs_human_review=False,
):

    for level in (1, 2):
        driver.get(
            live_server.url
            + reverse(
                f"l{level}_citation_detail", args=[review.id, citation.id]
            )
        )
        panel = driver.find_element(
            By.XPATH,
            f"//section[.//h2[normalize-space()='L{level} screening results']]",
        )
        details = panel.find_element(
            By.CSS_SELECTOR, ".question-panel > details"
        )
        if details.get_attribute("open") is None:
            summary = details.find_element(By.CSS_SELECTOR, "summary")
            scroll_into_view(driver, summary)
            summary.click()
        assert expected_text in panel.text
        if expected_class is not None:
            assert panel.find_element(
                By.CSS_SELECTOR, expected_class
            ).is_displayed()
        snapshot = panel.find_element(
            By.XPATH,
            ".//dt[normalize-space()='Critical agent review']/following-sibling::dd[1]",
        )
        snapshot_path = save_screenshot(
            driver,
            snapshot_name=f"l{level}-critical-{state}",
            element=snapshot,
        )
        assert snapshot_path.is_file()
        if needs_human_review:
            summary = panel.find_element(By.CSS_SELECTOR, ".question-summary")
            status = summary.find_element(
                By.CSS_SELECTOR, "strong.text-danger"
            )
            assert status.text == "Needs human review"
            assert save_screenshot(
                driver,
                snapshot_name=f"l{level}-sidebar-{state}",
                element=summary,
            ).is_file()
            validation = driver.find_element(By.ID, "citation-validation")
            assert "Needs human review" in validation.text
            assert "Was AI correct?" not in validation.text
            assert save_screenshot(
                driver,
                snapshot_name=f"l{level}-decision-summary-{state}",
                element=validation,
            ).is_file()


def test_critical_agent_agrees_visual(
    live_server, driver, admin_user, force_login, save_screenshot
):
    review, citation = _create_screening_results(
        ScreeningResultStatus.COMPLETED
    )
    force_login(admin_user)
    _capture_detail_panels(
        live_server,
        driver,
        save_screenshot,
        review,
        citation,
        "agrees",
        "Critical agent agrees (confidence 92%)",
        ".alert-success",
    )


def test_critical_agent_agrees_below_threshold_visual(
    live_server, driver, admin_user, force_login, save_screenshot
):
    review, citation = _create_screening_results(
        ScreeningResultStatus.COMPLETED, critical_confidence=0.86
    )
    force_login(admin_user)
    _capture_detail_panels(
        live_server,
        driver,
        save_screenshot,
        review,
        citation,
        "agrees-below-threshold",
        "The confidence is below the required threshold of 90%.",
        ".alert-danger",
        needs_human_review=True,
    )


def test_critical_agent_disagrees_visual(
    live_server, driver, admin_user, force_login, save_screenshot
):
    review, citation = _create_screening_results(
        ScreeningResultStatus.COMPLETED,
        disagrees=True,
        critical_confidence=0.79,
    )
    force_login(admin_user)
    _capture_detail_panels(
        live_server,
        driver,
        save_screenshot,
        review,
        citation,
        "disagrees",
        "Critical agent disagrees — Exclude (confidence 79%)",
        ".alert-danger",
    )


def test_critical_agent_loading_visual(
    live_server, driver, admin_user, force_login, save_screenshot
):
    review, citation = _create_screening_results(ScreeningResultStatus.PENDING)
    force_login(admin_user)
    _capture_detail_panels(
        live_server,
        driver,
        save_screenshot,
        review,
        citation,
        "loading",
        "Critical agent review is loading.",
        '[role="status"]',
    )


def test_critical_agent_error_visual(
    live_server, driver, admin_user, force_login, save_screenshot
):
    review, citation = _create_screening_results(
        ScreeningResultStatus.ABANDONED
    )
    force_login(admin_user)
    _capture_detail_panels(
        live_server,
        driver,
        save_screenshot,
        review,
        citation,
        "error",
        "Critical agent review could not be completed.",
        '[role="alert"]',
    )
