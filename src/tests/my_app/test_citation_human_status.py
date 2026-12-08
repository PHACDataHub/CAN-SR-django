import pytest

from my_app.model_factories import CitationFactory, CitationValidationFactory
from my_app.models import Citation, CitationHumanStatus


@pytest.mark.parametrize(
    "stage, decision, expected",
    [
        ("l1", "in", CitationHumanStatus.In),
        ("l2", "out", CitationHumanStatus.Out),
    ],
)
def test_human_status_is_stage_and_citation_specific(
    stage, decision, expected, django_assert_num_queries
):
    citation = CitationFactory()
    other = CitationFactory(dataset=citation.dataset, order=citation.order + 1)
    validation = CitationValidationFactory(
        citation=citation, stage=stage, decision=decision
    )
    queryset = (
        Citation.objects.filter(dataset=citation.dataset)
        .add_l1_human_status()
        .add_l2_human_status()
    )
    field = f"{stage}_human_status"
    with django_assert_num_queries(1):
        rows = list(queryset)
        assert getattr(rows[0], field) == expected
        assert getattr(rows[1], field) == CitationHumanStatus.Unanswered
    for other_stage in {"l1", "l2"} - {stage}:
        assert (
            getattr(rows[0], f"{other_stage}_human_status")
            == CitationHumanStatus.Unanswered
        )
    validation.ai_decision = None
    validation.decision = None
    validation.save()
    assert (
        getattr(queryset.get(pk=citation.pk), field)
        == CitationHumanStatus.Unanswered
    )
