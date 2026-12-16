from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

import pytest
from freezegun import freeze_time
from phac_aspc.rules import patch_rules

from my_app.model_factories import (
    BulkWorkflowRequestFactory,
    CitationValidationFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningQuestionOptionFactory,
    L1ScreeningResultFactory,
    ParameterExtractionResultFactory,
)
from my_app.models import (
    BulkWorkflowRequest,
    CitationValidation,
    L1CriticalScreeningResult,
)
from my_app.services.bulk_workflow import QueueBulkResultsService
from tests.bulk_workflow_cases import bulk_context

pytestmark = pytest.mark.view


def launch_url(phase, review):
    if phase == 1:
        return reverse("phase1_bulk_workflow", args=[review.pk])
    return reverse("phase3_bulk_workflow", args=[review.pk])


def status_url(phase, review, bulk):
    if phase == 1:
        return reverse(
            "phase1_bulk_workflow_status", args=[review.pk, bulk.pk]
        )
    return reverse("phase3_bulk_workflow_status", args=[review.pk, bulk.pk])


@pytest.mark.parametrize("phase", [1, 3])
def test_bulk_launch_status_and_list_links(
    phase, vanilla_client, vanilla_user
):
    review, citations, _, _ = bulk_context(phase)
    url = launch_url(phase, review)
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url)
        assert response.status_code == 200
        assert f"Phase {phase} workflow" in response.content.decode()
        assert b"should_download_pdf" not in response.content
        response = vanilla_client.post(url)
        assert response.status_code == 302
        bulk = BulkWorkflowRequest.objects.get()
        assert bulk.phase == phase
        assert bulk.requested_by == vanilla_user
        modal_url = status_url(phase, review, bulk)
        status = vanilla_client.get(modal_url, headers={"HX-Request": "true"})
        assert b"data-modal" in status.content
        assert status.status_code == 200
        assert b"Pending" in status.content
        assert citations[0].title in status.content.decode()
        if phase == 1:
            list_url = reverse("l1_citations_list", args=[review.pk])
            detail_url = reverse(
                "l1_citation_detail", args=[review.pk, citations[0].pk]
            )
        else:
            list_url = reverse(
                "parameter_extraction_citations_list", args=[review.pk]
            )
            detail_url = reverse(
                "parameter_extraction_citation_detail",
                args=[review.pk, citations[0].pk],
            )
        assert detail_url in status.content.decode()
        assert response.url == f"{list_url}?open_workflow={bulk.pk}"
        landing = vanilla_client.get(response.url).content.decode()
        assert f'hx-get="{modal_url}" hx-trigger="load"' in landing
        assert "data-open-bulk-workflow" in landing
        listing = vanilla_client.get(list_url).content.decode()
        assert "data-open-bulk-workflow" not in listing
        assert url in listing


@pytest.mark.parametrize("phase", [1, 3])
def test_bulk_views_require_review_access(phase, vanilla_client):
    review, _, _, _ = bulk_context(phase)
    bulk = BulkWorkflowRequestFactory(review=review, phase=phase)
    with patch_rules(can_access_review=False):
        assert vanilla_client.get(launch_url(phase, review)).status_code == 403
        assert (
            vanilla_client.post(launch_url(phase, review)).status_code == 403
        )
        assert (
            vanilla_client.get(status_url(phase, review, bulk)).status_code
            == 403
        )


@pytest.mark.parametrize("phase", [1, 3])
def test_configuration_error_is_shown_without_creating_request(
    phase, vanilla_client
):
    review, _, question, _ = bulk_context(phase)
    question.soft_delete()
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(launch_url(phase, review))
    assert response.status_code == 200
    assert b"Configure" in response.content
    assert b'role="alert"' in response.content
    assert not BulkWorkflowRequest.objects.exists()


@pytest.mark.parametrize("phase", [1, 3])
def test_pending_bulk_is_shown_as_form_error(phase, vanilla_client):
    review, _, _, _ = bulk_context(phase)
    QueueBulkResultsService(review, phase).perform()
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(launch_url(phase, review))
    assert response.status_code == 200
    assert b"already pending" in response.content
    assert BulkWorkflowRequest.objects.count() == 1


@pytest.mark.parametrize("phase", [1, 2, 3])
@pytest.mark.parametrize(
    ("positions", "expected_slice"),
    [
        ({}, slice(100)),
        ({"start": 101, "end": 102}, slice(100, 102)),
    ],
)
def test_bulk_launch_selects_eligible_citations_by_position(
    phase, positions, expected_slice, vanilla_client
):
    context_phase = 1 if phase == 2 else phase
    review, citations, question, _ = bulk_context(context_phase, count=103)
    eligible = citations
    url = launch_url(phase, review)
    options = {}
    if phase == 1:
        for _ in range(5):
            extra_question = L1ScreeningQuestionFactory(review=review)
            L1ScreeningQuestionOptionFactory(question=extra_question)
    elif phase == 2:
        eligible = citations[1:]
        for citation in eligible:
            CitationValidationFactory(citation=citation)
        url = reverse("phase2_bulk_workflow", args=[review.pk])
        options = {"should_download_pdf": "on"}
    else:
        eligible = citations[1:]
        CitationValidation.objects.filter(
            citation=citations[0], stage="l2"
        ).delete()

    expected_citations = eligible[expected_slice]
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(url, {**options, **positions})

    assert response.status_code == 302
    bulk = BulkWorkflowRequest.objects.get(review=review, phase=phase)
    if phase == 1:
        results = bulk.l1_results
        assert results.count() == 6 * len(expected_citations)
    elif phase == 2:
        results = bulk.citation_requests
        assert results.count() == len(expected_citations)
    else:
        results = bulk.parameter_results
        assert results.count() == len(expected_citations)
    assert set(results.values_list("citation_id", flat=True)) == {
        citation.pk for citation in expected_citations
    }


@pytest.mark.parametrize("phase", [1, 3])
def test_status_is_scoped_to_review_and_phase(phase, vanilla_client):
    review, _, _, _ = bulk_context(phase)
    foreign = BulkWorkflowRequestFactory(phase=phase)
    other_phase = BulkWorkflowRequestFactory(review=review, phase=2)
    with patch_rules(can_access_review=True):
        assert (
            vanilla_client.get(status_url(phase, review, foreign)).status_code
            == 404
        )
        assert (
            vanilla_client.get(
                status_url(phase, review, other_phase)
            ).status_code
            == 404
        )
        assert (
            vanilla_client.get(
                reverse(
                    "phase2_bulk_workflow_status",
                    args=[foreign.review_id, foreign.pk],
                )
            ).status_code
            == 404
        )


@pytest.mark.parametrize("phase", [1, 3])
def test_status_groups_questions_by_citation_and_waits_for_critical(
    phase, vanilla_client
):
    review, citations, _, _ = bulk_context(phase, count=1)
    bulk = QueueBulkResultsService(review, phase).perform()
    if phase == 1:
        bulk.l1_results.update(status="completed")
    else:
        bulk.parameter_results.update(status="completed")
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            status_url(phase, review, bulk), headers={"HX-Request": "true"}
        )
    body = response.content.decode()
    assert body.count(citations[0].title) == 1
    if phase == 1:
        assert ": Pending" in body
        L1CriticalScreeningResult.objects.create(
            initial_result=bulk.l1_results.get(), status="completed"
        )
        with patch_rules(can_access_review=True):
            response = vanilla_client.get(
                status_url(phase, review, bulk), headers={"HX-Request": "true"}
            )
        assert ": Completed" in response.content.decode()
    else:
        assert ": Completed" in body


@pytest.mark.parametrize(
    ("positions", "error"),
    [
        ({"start": 2}, b"Enter both citation positions"),
        ({"start": 2, "end": 1}, b"no greater than the end position"),
        ({"start": 2, "end": 102}, b"at most 100 citations"),
        ({"start": 0, "end": 1}, b"greater than or equal to 1"),
    ],
)
def test_bulk_launch_rejects_invalid_ranges(positions, error, vanilla_client):
    review, _, _, _ = bulk_context(1)
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(launch_url(1, review), positions)

    assert response.status_code == 200
    assert error in response.content
    assert not BulkWorkflowRequest.objects.exists()


def test_bulk_phase2_range_does_not_count_as_selected_process(vanilla_client):
    review, _, _, _ = bulk_context(1)
    url = reverse("phase2_bulk_workflow", args=[review.pk])
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(url, {"start": 1, "end": 1})

    assert response.status_code == 200
    assert b"Select at least one phase 2 process" in response.content
    assert not BulkWorkflowRequest.objects.exists()


@freeze_time("2026-12-02 12:00:00")
def test_screening_list_shows_recent_completed_bulk_runs(vanilla_client):
    review, _, _, _ = bulk_context(1)
    recent, expired = BulkWorkflowRequestFactory.create_batch(
        2, review=review, phase=1, status="completed"
    )
    BulkWorkflowRequest.objects.filter(pk=expired.pk).update(
        requested_at=timezone.now() - timedelta(hours=12)
    )

    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            reverse("l1_citations_list", args=[review.pk])
        )

    assert response.status_code == 200
    assert (
        f'hx-get="{status_url(1, review, recent)}"'
        in response.content.decode()
    )
    assert status_url(1, review, expired) not in response.content.decode()


@pytest.mark.parametrize(
    "phase,result_factory",
    [(1, L1ScreeningResultFactory), (3, ParameterExtractionResultFactory)],
)
@pytest.mark.parametrize("rerun", [False, True])
def test_bulk_launch_replaces_existing_results_only_when_requested(
    phase, result_factory, rerun, vanilla_client
):
    review, citations, question, _ = bulk_context(phase)
    existing = result_factory(
        citation=citations[0], question=question, status="completed"
    )
    data = {}
    if rerun:
        data["overwrite_existing"] = "on"
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(launch_url(phase, review), data)

    assert response.status_code == 302
    bulk = BulkWorkflowRequest.objects.get(review=review, phase=phase)
    results = bulk.l1_results if phase == 1 else bulk.parameter_results
    assert results.filter(citation=citations[1]).exists()
    assert results.filter(citation=citations[0]).exists() == rerun
    assert type(existing).objects.filter(pk=existing.pk).exists() != rerun
