from typing import NamedTuple

from django.urls import reverse

import pytest
from bs4 import BeautifulSoup
from phac_aspc.rules import patch_rules

from my_app.constants import DEFAULT_CONFIDENCE
from my_app.model_factories import (
    CitationFactory,
    CitationValidationFactory,
    L1HumanAnswerFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningQuestionOptionFactory,
    L1ScreeningResultFactory,
    L2HumanAnswerFactory,
    L2ScreeningQuestionFactory,
    L2ScreeningQuestionOptionFactory,
    L2ScreeningResultFactory,
)
from my_app.models import (
    Citation,
    CitationAIStatus,
    CitationHumanStatus,
    CitationStatus,
    L1CriticalScreeningResult,
    L2CriticalScreeningResult,
    ScreeningActions,
    ScreeningResultStatus,
    ValidationDecision,
)
from my_app.queries import ReviewStage, get_citations_for_stage

pytestmark = pytest.mark.backend


class ScreeningLayer(NamedTuple):
    question_factory: type
    option_factory: type
    human_factory: type
    result_factory: type
    critical_model: type
    stage: str

    @property
    def field(self):
        return f"{self.stage}_overall_status"


@pytest.fixture(
    params=[
        pytest.param(
            ScreeningLayer(
                L1ScreeningQuestionFactory,
                L1ScreeningQuestionOptionFactory,
                L1HumanAnswerFactory,
                L1ScreeningResultFactory,
                L1CriticalScreeningResult,
                "l1",
            ),
            id="L1",
        ),
        pytest.param(
            ScreeningLayer(
                L2ScreeningQuestionFactory,
                L2ScreeningQuestionOptionFactory,
                L2HumanAnswerFactory,
                L2ScreeningResultFactory,
                L2CriticalScreeningResult,
                "l2",
            ),
            id="L2",
        ),
    ]
)
def layer(request):
    return request.param


def get_status(layer, citation):
    queryset = getattr(Citation.objects, f"add_{layer.stage}_overall_status")()
    return getattr(queryset.get(pk=citation.pk), layer.field)


def make_human(layer, citation, question, action=ScreeningActions.ScreenIn):
    return layer.human_factory(
        citation=citation,
        question=question,
        selected_option=layer.option_factory(
            question=question, screening_action=action
        ),
    )


def make_ai(
    layer,
    citation,
    question,
    action=ScreeningActions.ScreenIn,
    confidence=DEFAULT_CONFIDENCE,
    critical_confidence=DEFAULT_CONFIDENCE,
    status=ScreeningResultStatus.COMPLETED,
    critical_status=ScreeningResultStatus.COMPLETED,
    with_critical=True,
):
    result = layer.result_factory(
        citation=citation,
        question=question,
        status=status,
        confidence=confidence,
        selected_option=layer.option_factory(
            question=question, screening_action=action
        ),
    )
    if with_critical:
        layer.critical_model.objects.create(
            initial_result=result,
            status=critical_status,
            confidence=critical_confidence,
        )
    return result


def test_no_active_answers_is_unanswered(layer):
    # Empty reviews and unanswered questions must not imply inclusion.
    citation = CitationFactory()
    assert get_status(layer, citation) == CitationStatus.Unanswered
    layer.question_factory(review=citation.dataset.review)
    assert get_status(layer, citation) == CitationStatus.Unanswered


@pytest.fixture(
    params=[
        pytest.param(
            (DEFAULT_CONFIDENCE, CitationAIStatus.AutoExcluded),
            id="confident-exclusion",
        ),
        pytest.param(
            (0.86, CitationAIStatus.AmbiguouslyIncluded),
            id="86-percent-critical-agreement",
        ),
    ]
)
def mixed_ai_answers(layer, request):
    critical_confidence, expected_status = request.param
    citation = CitationFactory()
    review = citation.dataset.review
    exclusion, inclusion, disputed = layer.question_factory.create_batch(
        3, review=review
    )
    make_ai(
        layer,
        citation,
        exclusion,
        ScreeningActions.ScreenOut,
        critical_confidence=critical_confidence,
    )
    make_ai(layer, citation, inclusion)
    result = make_ai(layer, citation, disputed)
    critical = result.critical_result
    critical.selected_option = layer.option_factory(
        question=disputed, screening_action=ScreeningActions.ScreenOut
    )
    critical.save(update_fields=["selected_option"])
    return citation, expected_status


def test_ai_status_with_mixed_answers(layer, mixed_ai_answers):
    citation, expected_status = mixed_ai_answers
    queryset = getattr(Citation.objects, f"add_{layer.stage}_ai_status")()
    annotated = queryset.get(pk=citation.pk)
    assert getattr(annotated, f"{layer.stage}_ai_status") == expected_status


@pytest.mark.view
def test_citation_detail_ai_decision_with_mixed_answers(
    vanilla_client, layer, mixed_ai_answers
):
    citation, expected_status = mixed_ai_answers
    route = "l1_citation_detail"
    if layer.stage == "l2":
        route = "l2_citation_detail"
    url = reverse(route, args=[citation.dataset.review_id, citation.pk])
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url)
    assert response.status_code == 200
    page = BeautifulSoup(response.content, "html.parser")
    decision = page.select_one("#citation-validation-ai-decision strong")
    if expected_status == CitationAIStatus.AutoExcluded:
        assert decision is not None
        assert decision.get_text(strip=True) == ValidationDecision.Out.label
    else:
        assert decision is not None
        assert decision.get_text(strip=True) == "Needs human review"
        validation = page.select_one("#citation-validation")
        assert (
            validation.select_one('input[name="ai_baseline"]')["value"] == ""
        )
        assert "Was AI correct?" not in validation.get_text()
        panels = page.select(".question-panel")
        assert (
            sum(
                panel.select_one(".question-summary strong.text-danger")
                is not None
                for panel in panels
            )
            == 2
        )
        low_confidence = next(
            alert
            for alert in page.select(".question-panel .alert-danger")
            if "Critical agent agrees (confidence 86%)" in alert.get_text()
        )
        assert (
            "below the required threshold of 90%" in low_confidence.get_text()
        )
        validation_url = reverse(
            "citation_validation",
            args=[citation.dataset.review_id, citation.pk, layer.stage],
        )
        with patch_rules(can_access_review=True):
            response = vanilla_client.post(
                validation_url,
                {"ai_baseline": "", "decision": ValidationDecision.Out},
            )
        assert response.status_code == 200
        validation_record = citation.validations.get(stage=layer.stage)
        assert validation_record.decision == ValidationDecision.Out
        assert validation_record.ai_decision is None


@pytest.mark.parametrize(
    "action, expected",
    [
        (ScreeningActions.ScreenIn, CitationStatus.In),
        (ScreeningActions.ScreenOut, CitationStatus.Out),
    ],
)
def test_ai_decision(layer, action, expected):
    # Each source can independently decide a citation using a valid answer.
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    make_ai(layer, citation, question, action)
    assert get_status(layer, citation) == expected


@pytest.mark.parametrize(
    "kwargs",
    [
        {"confidence": 0.89},
        {"critical_confidence": 0.89},
        {"confidence": None},
        {"critical_confidence": None},
        {"with_critical": False},
        {"status": ScreeningResultStatus.PENDING},
        {"status": ScreeningResultStatus.NOT_STARTED},
        {"status": ScreeningResultStatus.ABANDONED},
        {"critical_status": ScreeningResultStatus.PENDING},
        {"critical_status": ScreeningResultStatus.NOT_STARTED},
        {"critical_status": ScreeningResultStatus.ABANDONED},
    ],
)
@pytest.mark.parametrize(
    "action", [ScreeningActions.ScreenIn, ScreeningActions.ScreenOut]
)
def test_unconfirmed_ai_is_ambiguous(layer, kwargs, action):
    # AI records exist, but neither action is decisive without completed
    # confirmation.
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    make_ai(layer, citation, question, action=action, **kwargs)
    assert get_status(layer, citation) == CitationStatus.Ambiguous


@pytest.mark.parametrize(
    "action", [ScreeningActions.ScreenIn, ScreeningActions.ScreenOut]
)
def test_critical_disagreement_is_ambiguous(layer, action):
    # A critical result selecting an option cannot confirm the initial
    # decision.
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    result = make_ai(layer, citation, question, action)
    critical = result.critical_result
    critical.selected_option = result.selected_option
    critical.save(update_fields=["selected_option"])
    assert get_status(layer, citation) == CitationStatus.Ambiguous


@pytest.mark.parametrize(
    "question_threshold, review_threshold, confidence, expected",
    [
        (None, None, DEFAULT_CONFIDENCE, CitationStatus.In),
        (None, 0.8, 0.8, CitationStatus.In),
        (0.7, 0.8, 0.7, CitationStatus.In),
        (0.9, 0.8, 0.8, CitationStatus.Ambiguous),
        (0.0, 0.9, 0.0, CitationStatus.In),
    ],
)
@pytest.mark.parametrize(
    "action", [ScreeningActions.ScreenIn, ScreeningActions.ScreenOut]
)
def test_ai_threshold_fallback_and_equality(
    layer, question_threshold, review_threshold, confidence, expected, action
):
    # Both AI actions use question/review/default thresholds and accept
    # equality.
    citation = CitationFactory()
    review = citation.dataset.review
    review.confidence = review_threshold
    review.save(update_fields=["confidence"])
    question = layer.question_factory(
        review=review, confidence=question_threshold
    )
    make_ai(
        layer,
        citation,
        question,
        action,
        confidence=confidence,
        critical_confidence=confidence,
    )
    if expected == CitationStatus.In and action == ScreeningActions.ScreenOut:
        expected = CitationStatus.Out
    assert get_status(layer, citation) == expected


@pytest.mark.parametrize("invalid", ["deleted", "wrong_question"])
@pytest.mark.parametrize(
    "action", [ScreeningActions.ScreenIn, ScreeningActions.ScreenOut]
)
def test_invalid_options_are_ambiguous(layer, invalid, action):
    # Invalid options supply no decision, but their records prevent Unanswered.
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    answer = make_ai(layer, citation, question, action)
    if invalid == "deleted":
        answer.selected_option.soft_delete()
    else:
        other_question = layer.question_factory(review=citation.dataset.review)
        answer.selected_option = layer.option_factory(
            question=other_question, screening_action=action
        )
        answer.save(update_fields=["selected_option"])
        other_question.soft_delete()
    assert get_status(layer, citation) == CitationStatus.Ambiguous


def test_missing_ai_selected_option_is_ambiguous(layer):
    # Completed AI work without an option is still an answer record, not a
    # decision.
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    result = make_ai(layer, citation, question)
    result.selected_option = None
    result.save(update_fields=["selected_option"])
    assert get_status(layer, citation) == CitationStatus.Ambiguous


@pytest.mark.parametrize(
    "human_action, expected",
    [
        (ScreeningActions.ScreenIn, CitationStatus.In),
        (ScreeningActions.ScreenOut, CitationStatus.Out),
    ],
)
def test_human_overrides_conflicting_ai(layer, human_action, expected):
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    if human_action == ScreeningActions.ScreenIn:
        opposite = ScreeningActions.ScreenOut
    else:
        opposite = ScreeningActions.ScreenIn
    make_ai(layer, citation, question, opposite)
    make_human(layer, citation, question, human_action)
    assert get_status(layer, citation) != expected
    validation = CitationValidationFactory(
        citation=citation,
        stage=layer.stage,
        ai_decision="incorrect",
        decision=expected,
    )
    assert get_status(layer, citation) == expected
    validation.ai_decision = None
    validation.decision = None
    validation.save()
    assert get_status(layer, citation) != expected


@pytest.mark.parametrize(
    "action, expected",
    [
        (ScreeningActions.ScreenIn, CitationStatus.In),
        (ScreeningActions.ScreenOut, CitationStatus.Out),
    ],
)
def test_invalid_human_allows_valid_ai_fallback(layer, action, expected):
    citation = CitationFactory()
    question = layer.question_factory(review=citation.dataset.review)
    make_ai(layer, citation, question, action)
    answer = make_human(layer, citation, question)
    answer.selected_option.soft_delete()
    assert get_status(layer, citation) == expected


def test_partial_ai_inclusion_is_ambiguous_but_ai_exclusion_is_immediate(
    layer,
):
    citation = CitationFactory()
    review = citation.dataset.review
    first = layer.question_factory(review=review)
    second = layer.question_factory(review=review)
    make_ai(layer, citation, first)
    make_human(layer, citation, second)
    assert get_status(layer, citation) == CitationStatus.Ambiguous
    make_ai(layer, citation, second, ScreeningActions.ScreenOut)
    assert get_status(layer, citation) == CitationStatus.Out


def test_validation_controls_next_stage_eligibility(layer):
    included = CitationFactory()
    excluded = CitationFactory(dataset=included.dataset)
    question = layer.question_factory(review=included.dataset.review)
    make_ai(layer, included, question, ScreeningActions.ScreenOut)
    make_ai(layer, excluded, question)
    CitationValidationFactory(
        citation=included,
        stage=layer.stage,
        ai_decision="incorrect",
        decision="in",
    )
    CitationValidationFactory(
        citation=excluded,
        stage=layer.stage,
        ai_decision="incorrect",
        decision="out",
    )
    stage = ReviewStage.L2_SCREENING
    if layer.stage == "l2":
        stage = ReviewStage.PARAMETER_EXTRACTION
    assert list(
        get_citations_for_stage(included.dataset.review_id, stage)
    ) == [included]


def test_inactive_and_other_review_questions_are_ignored(layer):
    citation = CitationFactory()
    review = citation.dataset.review
    active = layer.question_factory(review=review)
    deleted = layer.question_factory(review=review)
    disabled = layer.question_factory(review=review, disable_screening=True)
    deleted.soft_delete()
    for question in [deleted, disabled, layer.question_factory()]:
        make_ai(layer, citation, question, ScreeningActions.ScreenOut)
    assert get_status(layer, citation) == CitationStatus.Unanswered
    make_ai(layer, citation, active)
    assert get_status(layer, citation) == CitationStatus.In


@pytest.mark.parametrize("citation_count", [1, 10])
def test_annotation_is_optional_chainable_and_uses_one_query(
    layer, citation_count, django_assert_num_queries
):
    # Both stage annotations must stay optional and fetch decisions without N+1
    # queries.
    first = CitationFactory()
    citations = [first] + CitationFactory.create_batch(
        citation_count - 1, dataset=first.dataset
    )
    for citation in citations:
        CitationValidationFactory(citation=citation, stage=layer.stage)
    assert not hasattr(Citation.objects.get(pk=first.pk), layer.field)
    other_stage = "l2"
    if layer.stage == "l2":
        other_stage = "l1"
    with django_assert_num_queries(1):
        queryset = (
            Citation.objects.filter(dataset=first.dataset)
            .add_l1_overall_status()
            .add_l2_overall_status()
        )
        queryset = queryset.filter(**{layer.field: CitationStatus.In})
        rows = list(queryset)
        assert len(rows) == citation_count
        assert all(
            getattr(row, layer.field) == CitationStatus.In for row in rows
        )
        assert all(
            getattr(row, f"{other_stage}_overall_status")
            == CitationStatus.Unanswered
            for row in rows
        )
