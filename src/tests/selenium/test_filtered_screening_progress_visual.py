from urllib.parse import urlencode

from django.urls import reverse

import pytest
from selenium.webdriver.common.by import By

from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    CitationValidationFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningResultFactory,
    L2ScreeningQuestionFactory,
    L2ScreeningResultFactory,
)
from my_app.models import ScreeningResultStatus


@pytest.mark.parametrize(
    ("stage", "route", "question_factory", "result_factory"),
    [
        (
            "l1",
            "l1_citations_list",
            L1ScreeningQuestionFactory,
            L1ScreeningResultFactory,
        ),
        (
            "l2",
            "l2_citations_list",
            L2ScreeningQuestionFactory,
            L2ScreeningResultFactory,
        ),
    ],
    ids=["l1", "l2"],
)
def test_filtered_screening_progress_visual(
    stage,
    route,
    question_factory,
    result_factory,
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    settings,
):
    settings.ENABLE_HTMX_POLLING = False
    dataset = CitationDatasetFactory(review__disable_filtering=True)
    citations = CitationFactory.create_batch(
        6, dataset=dataset, title="Community health study"
    )
    CitationFactory(dataset=dataset, title="Excluded study")
    question = question_factory(review=dataset.review)
    for citation in citations[:2]:
        CitationValidationFactory(citation=citation, stage=stage)
    for citation in citations[1:3]:
        result_factory(
            citation=citation,
            question=question,
            status=ScreeningResultStatus.COMPLETED,
        )

    force_login(admin_user)
    path = reverse(route, args=[dataset.review_id])
    query = urlencode({"search": "Community health"})
    driver.get(f"{live_server.url}{path}?{query}")

    progress = driver.find_element(
        By.ID, f"{stage}-filtered-screening-progress"
    )
    assert [
        count.text for count in progress.find_elements(By.TAG_NAME, "dd")
    ] == [
        "2",
        "1",
        "3",
    ]
    for color in ("success", "warning", "secondary"):
        assert progress.find_element(
            By.CSS_SELECTOR, f".progress-bar.bg-{color}"
        ).is_displayed()

    assert save_screenshot(
        driver, f"{stage}-filtered-screening-progress", element=progress
    ).is_file()
