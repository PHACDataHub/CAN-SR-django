from django.urls import reverse

import pytest
from phac_aspc.rules import patch_rules

from my_app.model_factories import CitationFactory, CitationValidationFactory
from my_app.models import (
    AIValidation,
    Citation,
    ScreeningActions,
    ScreeningResultStatus,
    ValidationDecision,
)
from my_app.queries import (
    ReviewStage,
    get_citation_validation_metrics,
    get_citations_for_stage,
)
from tests.detail_modal_cases import panel_case
from tests.utils_for_testing import soup_from_str


@pytest.mark.parametrize("baseline", ["in", "out"])
@pytest.mark.parametrize("stage", ["l1", "l2"])
def test_validation_endpoint(vanilla_client, stage, baseline):
    data = panel_case(stage, "ai-only")
    if baseline == "out":
        data.result.selected_option = data.question.options.get(
            screening_action=ScreeningActions.ScreenOut
        )
        data.result.save(update_fields=["selected_option"])
    url = reverse(
        "citation_validation", args=[data.review.pk, data.citation.pk, stage]
    )
    with patch_rules(can_access_review=False):
        assert vanilla_client.post(url).status_code == 403
    with patch_rules(can_access_review=True):
        opposite = "out" if baseline == "in" else "in"
        for decision, assessment, editing in (
            (opposite, AIValidation.Incorrect, False),
            (baseline, AIValidation.Correct, True),
            ("", None, True),
        ):
            payload = {"ai_baseline": baseline, "decision": decision}
            if editing:
                payload.update(edit="1", notes="Reviewer notes")
            else:
                payload["notes"] = "Ignored outside the modal"
            response = vanilla_client.post(url, payload)
            assert response.status_code == 200
            validation = data.citation.validations.get(stage=stage)
            assert validation.ai_decision == assessment
            assert validation.decision == (decision or None)
            assert validation.notes == ("Reviewer notes" if editing else "")
            assert validation.user_id == response.wsgi_request.user.id
            assert validation.timestamp is not None
            if assessment:
                assert validation.ai_screened_in == (baseline == "in")
        assert b"Was AI correct?" in response.content
        wrong_review = CitationFactory().dataset.review_id
        assert (
            vanilla_client.post(
                reverse(
                    "citation_validation",
                    args=[wrong_review, data.citation.pk, stage],
                ),
            ).status_code
            == 404
        )


def test_existing_answer_suppresses_reasoning_prompt(vanilla_client):
    data = panel_case("l1", "disagreement")
    url = reverse(
        "citation_validation", args=[data.review.pk, data.citation.pk, "l1"]
    )
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(
            url, {"ai_baseline": "in", "decision": "out"}
        )
    soup = soup_from_str(response.content)
    assert "Human screening decision: Screen out" in soup.get_text()
    assert "explain why you disagreed" not in soup.get_text()


def test_validation_metrics_use_recorded_ai_baseline():
    citation = CitationFactory()
    CitationValidationFactory(
        citation=citation,
        stage="l1",
        ai_decision=AIValidation.Incorrect,
        decision=ValidationDecision.In,
    )
    CitationFactory(dataset=citation.dataset)
    metric = get_citation_validation_metrics(
        Citation.objects.filter(dataset=citation.dataset), "l1"
    )
    assert metric.observations == 1
    assert metric.false_positives == 1
    assert metric.missing == 1


@pytest.mark.parametrize("stage", ["l1", "l2"])
def test_manual_decision_updates_screening_and_review_progress(
    vanilla_client, stage
):
    data = panel_case(stage, "pending")
    url = reverse(
        "citation_validation", args=[data.review.pk, data.citation.pk, stage]
    )
    with patch_rules(can_access_review=True):
        response = vanilla_client.post(
            url, {"ai_baseline": "", "decision": "in"}
        )
        assert response.status_code == 200
        soup = soup_from_str(response.content)
        assert "You can still run AI screening manually" in soup.get_text()
        assert (
            soup.select_one('[role="progressbar"]')["aria-valuenow"] == "100"
        )
        modal = vanilla_client.get(url, {"edit": "1"})
        assert b'name="notes"' in modal.content
        response = vanilla_client.post(
            url,
            {
                "edit": "1",
                "ai_baseline": "",
                "decision": "out",
                "notes": "Manual review",
            },
        )
        assert response.status_code == 200
    validation = data.citation.validations.get(stage=stage)
    assert validation.ai_decision is None
    assert validation.decision == ValidationDecision.Out
    assert validation.notes == "Manual review"
    for kind in ("human_status", "overall_status"):
        field = f"{stage}_{kind}"
        annotated = getattr(Citation.objects, f"add_{field}")().get(
            pk=data.citation.pk
        )
        assert getattr(annotated, field) == "out"
    assert (
        get_citation_validation_metrics(
            Citation.objects.filter(pk=data.citation.pk), stage
        ).observations
        == 0
    )


@pytest.mark.parametrize(
    "stage, next_stage",
    [
        ("l1", ReviewStage.L2_SCREENING),
        ("l2", ReviewStage.PARAMETER_EXTRACTION),
    ],
)
def test_manual_exclusion_applies_without_screening_questions(
    stage, next_stage
):
    citation = CitationFactory()
    included = CitationFactory(dataset=citation.dataset)
    CitationValidationFactory(
        citation=citation, stage=stage, decision="out", ai_decision=None
    )
    assert list(
        get_citations_for_stage(citation.dataset.review_id, next_stage)
    ) == [included]


def test_editing_notes_preserves_manual_decision_after_ai_screening(
    vanilla_client,
):
    data = panel_case("l1", "ai-only")
    data.result.status = ScreeningResultStatus.PENDING
    data.result.save(update_fields=["status"])
    url = reverse(
        "citation_validation", args=[data.review.pk, data.citation.pk, "l1"]
    )
    with patch_rules(can_access_review=True):
        assert (
            vanilla_client.post(
                url, {"decision": "out", "ai_baseline": ""}
            ).status_code
            == 200
        )
        data.result.status = ScreeningResultStatus.COMPLETED
        data.result.save(update_fields=["status"])
        response = vanilla_client.post(
            url,
            {
                "edit": "1",
                "decision": "out",
                "ai_baseline": "in",
                "notes": "Added after AI screening",
            },
        )
    assert response.status_code == 200
    assert b"AI screening decision:" in response.content
    validation = data.citation.validations.get(stage="l1")
    assert validation.ai_decision is None
    assert validation.decision == "out"
    assert validation.notes == "Added after AI screening"
