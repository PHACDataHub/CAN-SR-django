from pathlib import Path

from django.core.files.base import ContentFile
from django.urls import reverse

import pytest

from my_app.model_factories import (
    BulkWorkflowRequestFactory,
    CitationDatasetFactory,
    CitationFactory,
    DocumentFactory,
    FigureExtractionResultFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningResultFactory,
    L2ScreeningQuestionFactory,
    L2ScreeningResultFactory,
    ParameterExtractionResultFactory,
    ParameterFactory,
    Phase2CitationWorkflowRequestFactory,
    TextExtractionResultFactory,
)
from my_app.models.document import FigureExtractionStatus, TextExtractionStatus
from my_app.models.screening_results import (
    L1CriticalScreeningResult,
    L2CriticalScreeningResult,
    ScreeningResultStatus,
)
from tests.playwright.browser_actions import By
from tests.playwright.browser_actions import Conditions as ec
from tests.playwright.browser_actions import WebDriverWait


@pytest.mark.parametrize(
    "phase, list_prefix, question_factory, result_factory, critical_model, labels",
    [
        (
            1,
            "l1",
            L1ScreeningQuestionFactory,
            L1ScreeningResultFactory,
            L1CriticalScreeningResult,
            ["Not started", "Partially screened", "Fully screened"],
        ),
        (
            2,
            "l2",
            L2ScreeningQuestionFactory,
            L2ScreeningResultFactory,
            L2CriticalScreeningResult,
            [
                "Not started",
                "PDF available",
                "PDF processed",
                "Partially screened",
                "Fully screened",
            ],
        ),
        (
            3,
            "parameter_extraction",
            ParameterFactory,
            ParameterExtractionResultFactory,
            None,
            [
                "Not started",
                "Parameters partially extracted",
                "All parameters extracted",
            ],
        ),
    ],
)
def test_citation_phase_progress_visual(
    phase,
    list_prefix,
    question_factory,
    result_factory,
    critical_model,
    labels,
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    settings,
):
    settings.ENABLE_HTMX_POLLING = False
    dataset = CitationDatasetFactory(review__disable_filtering=True)
    citations = [
        CitationFactory(
            dataset=dataset, order=step, abstract="A community health study."
        )
        for step in range(len(labels))
    ]
    questions = question_factory.create_batch(2, review=dataset.review)

    if phase in (2, 3):
        pdf = (
            Path(__file__).parents[3] / "my_app" / "test_doc.pdf"
        ).read_bytes()
        for citation in citations[1:]:
            citation.document = DocumentFactory(
                file=ContentFile(pdf, name="study.pdf")
            )
            citation.save(update_fields=["document"])

    if phase == 2:
        for citation in citations[1:]:
            TextExtractionResultFactory(
                document=citation.document,
                status=TextExtractionStatus.COMPLETED,
            )
        for citation in citations[2:]:
            FigureExtractionResultFactory(
                document=citation.document,
                status=FigureExtractionStatus.COMPLETED,
            )

    result_factory(
        citation=citations[0],
        question=questions[0],
        status=ScreeningResultStatus.PENDING,
    )
    for question in questions:
        result = result_factory(
            citation=citations[-1],
            question=question,
            status=ScreeningResultStatus.COMPLETED,
        )
        if critical_model:
            critical_model.objects.create(
                initial_result=result, status=ScreeningResultStatus.COMPLETED
            )
            result_factory(
                citation=citations[-2],
                question=question,
                status=ScreeningResultStatus.COMPLETED,
            )
    if critical_model is None:
        result_factory(
            citation=citations[-2],
            question=questions[0],
            status=ScreeningResultStatus.COMPLETED,
        )

    workflow = BulkWorkflowRequestFactory(review=dataset.review, phase=phase)
    if phase == 2:
        for citation in citations:
            Phase2CitationWorkflowRequestFactory(
                citation=citation, bulk_request=workflow
            )
    else:
        result_factory._meta.model.objects.filter(
            citation__in=citations[1:]
        ).update(bulk_request=workflow)

    force_login(admin_user)
    driver.get(
        live_server.url
        + reverse(f"{list_prefix}_citations_list", args=[dataset.review_id])
    )
    if phase == 3:
        summary = driver.find_element(By.CLASS_NAME, "phase-progress-summary")
        assert [
            item.text for item in summary.find_elements(By.TAG_NAME, "dt")
        ] == labels
        assert [
            item.text for item in summary.find_elements(By.TAG_NAME, "dd")
        ] == ["1"] * len(labels)
        assert save_screenshot(
            driver, f"{list_prefix}-progress-summary", element=summary
        ).is_file()
    else:
        assert not driver.find_elements(
            By.CLASS_NAME, "phase-progress-summary"
        )
        panel = driver.find_element(
            By.ID, f"{list_prefix}-screening-progress-panel"
        )
        assert [
            caption.text
            for caption in panel.find_elements(By.TAG_NAME, "caption")
        ] == ["Overall screening status"]
        assert save_screenshot(
            driver, f"{list_prefix}-progress-panel", element=panel
        ).is_file()
    rows = driver.find_elements(By.CLASS_NAME, "citation-item")
    progress_text = ".citation-phase-progress-text"
    row_labels = [
        f"Progress: {label} ({step}/{len(labels) - 1})"
        for step, label in enumerate(labels)
    ]
    assert [
        row.find_element(By.CSS_SELECTOR, progress_text).text for row in rows
    ] == row_labels
    for step, row in enumerate(rows):
        assert not row.find_elements(
            By.CSS_SELECTOR, ".badge.bg-success, [role=progressbar]"
        )
        assert save_screenshot(
            driver, f"{list_prefix}-progress-row-{step}", element=row
        ).is_file()

    result.status = ScreeningResultStatus.PENDING
    result.save(update_fields=["status"])
    driver.find_element(By.ID, "refresh-button").click()
    WebDriverWait(driver, 10).until(
        lambda browser: [
            node.text
            for node in browser.find_elements(By.CSS_SELECTOR, progress_text)
        ]
        == [*row_labels[:-1], row_labels[-2]]
    )
    result.status = ScreeningResultStatus.COMPLETED
    result.save(update_fields=["status"])

    driver.get(
        live_server.url
        + reverse(
            f"{list_prefix}_citation_detail",
            args=[dataset.review_id, citations[-2].pk],
        )
    )
    progress = driver.find_element(By.CLASS_NAME, "citation-phase-progress")
    assert progress.text == labels[-2]
    sidebar_selector = (
        ".citation-workflow-sidebar > .vstack > section:first-child"
    )
    if phase == 1:
        sidebar_selector = ".l1-citation-screening-control"
    sidebar = driver.find_element(By.CSS_SELECTOR, sidebar_selector)
    assert not sidebar.find_elements(By.CSS_SELECTOR, ".badge.bg-success")
    assert save_screenshot(driver, f"{list_prefix}-progress-detail").is_file()

    driver.get(
        live_server.url
        + reverse(
            f"phase{phase}_bulk_workflow_status",
            args=[dataset.review_id, workflow.pk],
        )
    )
    modal = WebDriverWait(driver, 10).until(
        ec.visibility_of_element_located((By.ID, "bulk-workflow-status-modal"))
    )
    summary = modal.find_element(By.CLASS_NAME, "phase-progress-summary")
    assert [
        item.text for item in summary.find_elements(By.TAG_NAME, "dt")
    ] == labels
    member_labels = labels
    expected_counts = ["1"] * len(labels)
    if phase != 2:
        member_labels = labels[1:]
        expected_counts[0] = "0"
    assert [
        item.text for item in summary.find_elements(By.TAG_NAME, "dd")
    ] == expected_counts
    members = modal.find_elements(
        By.CSS_SELECTOR, "#bulk-workflow-status-content li"
    )
    assert sorted(
        member.text.rsplit(" - ", 1)[1] for member in members
    ) == sorted(member_labels)
    if phase == 2:
        assert all(": Pending - " in member.text for member in members)
    assert save_screenshot(
        driver,
        f"{list_prefix}-progress-bulk-modal",
        element=modal.find_element(By.CLASS_NAME, "modal-content"),
    ).is_file()
