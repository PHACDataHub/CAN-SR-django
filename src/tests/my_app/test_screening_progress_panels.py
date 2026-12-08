from django.urls import reverse

import pytest
from phac_aspc.rules import patch_rules

from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    CitationValidationFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningQuestionOptionFactory,
    L1ScreeningResultFactory,
    L2ScreeningQuestionFactory,
    L2ScreeningQuestionOptionFactory,
    L2ScreeningResultFactory,
    ReviewFactory,
)
from my_app.models import ScreeningActions, ScreeningResultStatus
from tests.utils_for_testing import soup_from_str

pytestmark = pytest.mark.view


@pytest.mark.parametrize("partial", [False, True])
@pytest.mark.parametrize("stage", ["l1", "l2", "parameter_extraction"])
def test_progress_panel_counts_all_review_citations_and_stage_statuses(
    vanilla_client, stage, partial
):
    review = ReviewFactory()
    dataset = CitationDatasetFactory(review=review)
    included = CitationFactory(dataset=dataset, title="Included citation")
    excluded = CitationFactory(dataset=dataset, title="Excluded citation")
    CitationFactory(dataset=dataset, title="Unanswered citation")
    CitationFactory()  # Another review must not affect the totals.

    for validation_stage, question_factory, option_factory, result_factory in (
        (
            "l1",
            L1ScreeningQuestionFactory,
            L1ScreeningQuestionOptionFactory,
            L1ScreeningResultFactory,
        ),
        (
            "l2",
            L2ScreeningQuestionFactory,
            L2ScreeningQuestionOptionFactory,
            L2ScreeningResultFactory,
        ),
    ):
        question = question_factory(review=review)
        question_factory(review=review, disable_screening=True)
        deleted = question_factory(review=review)
        deleted.soft_delete()
        screen_in = option_factory(
            question=question, screening_action=ScreeningActions.ScreenIn
        )
        CitationValidationFactory(citation=included, stage=validation_stage)
        result_factory(
            citation=included,
            question=question,
            selected_option=screen_in,
            status=ScreeningResultStatus.COMPLETED,
            confidence=0,
        )
        decision = "out" if validation_stage == "l2" else "in"
        CitationValidationFactory(
            citation=excluded, stage=validation_stage, decision=decision
        )

    if stage == "l1":
        if partial:
            url = reverse("l1_citations_list_partial", args=[review.id])
        else:
            url = reverse("l1_citations_list", args=[review.id])
    elif stage == "l2":
        if partial:
            url = reverse("l2_citations_list_partial", args=[review.id])
        else:
            url = reverse("l2_citations_list", args=[review.id])
    elif partial:
        url = reverse(
            "parameter_extraction_citations_list_partial", args=[review.id]
        )
    else:
        url = reverse("parameter_extraction_citations_list", args=[review.id])
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url, {"search": "Included citation"})

    assert response.status_code == 200
    panel_id = f"{stage}-screening-progress-panel"
    if stage == "parameter_extraction":
        panel_id = "parameter-extraction-progress-panel"
    panel = soup_from_str(response.content).find(id=panel_id)
    metrics = {
        label.get_text(): value.get_text()
        for label, value in zip(
            panel.select(":scope > dl > dt"), panel.select(":scope > dl > dd")
        )
    }
    statistics_button = panel.find("button", string="Detailed statistics")
    if stage == "parameter_extraction":
        assert statistics_button is None
    else:
        assert statistics_button["hx-target"] == "#modal-slot"
        assert statistics_button["hx-swap"] == "innerHTML"
        if stage == "l1":
            assert statistics_button["hx-get"] == reverse(
                "l1_screening_statistics", args=[review.id]
            )
        else:
            assert statistics_button["hx-get"] == reverse(
                "l2_screening_statistics", args=[review.id]
            )
    assert metrics["Total citations"] == "3"
    summary = panel.select_one(".phase-progress-summary")
    counts = {
        label.get_text(): value.get_text()
        for label, value in zip(summary.select("dt"), summary.select("dd"))
    }
    expected_counts = {
        "l1": {
            "Not started": "2",
            "Partially screened": "1",
            "Fully screened": "0",
        },
        "l2": {
            "Not started": "1",
            "PDF available": "0",
            "PDF processed": "0",
            "Partially screened": "1",
            "Fully screened": "0",
        },
        "parameter_extraction": {
            "Not started": "1",
            "Parameters partially extracted": "0",
            "All parameters extracted": "0",
        },
    }
    assert counts == expected_counts[stage]
    if stage != "l1":
        assert metrics["Screened-in citations from L1"] == "2"
    if stage == "parameter_extraction":
        assert metrics["Screened-in citations from L2"] == "1"
        assert len(metrics) == 3
        assert not panel.select("table")
        return

    assert metrics["Screening questions"] == "1"
    tables = {
        table.caption.get_text(): {
            row.th.get_text(): row.td.get_text()
            for row in table.select("tbody tr")
        }
        for table in panel.select("table")
    }
    total = 3
    human_counts = {"In": "2", "Out": "0", "Unanswered": "1"}
    if stage == "l2":
        total = 2
        human_counts = {"In": "1", "Out": "1", "Unanswered": "0"}
    assert tables["AI status"] == {
        "Not screened yet": str(total - 1),
        "Auto excluded": "0",
        "Confidently included": "0",
        "Ambiguously included": "1",
    }
    assert tables["Human status"] == human_counts
    assert tables["Overall screening status"] == {
        **human_counts,
        "Ambiguous": "0",
    }


@pytest.mark.parametrize(
    (
        "stage",
        "question_factory",
        "result_factory",
        "page_route",
        "partial_route",
    ),
    [
        (
            "l1",
            L1ScreeningQuestionFactory,
            L1ScreeningResultFactory,
            "l1_citations_list",
            "l1_citations_list_partial",
        ),
        (
            "l2",
            L2ScreeningQuestionFactory,
            L2ScreeningResultFactory,
            "l2_citations_list",
            "l2_citations_list_partial",
        ),
    ],
)
def test_filtered_screening_progress_spans_all_pages(
    vanilla_client,
    stage,
    question_factory,
    result_factory,
    page_route,
    partial_route,
):
    review = ReviewFactory(disable_filtering=True)
    dataset = CitationDatasetFactory(review=review)
    question = question_factory(review=review)
    citations = CitationFactory.create_batch(
        11, dataset=dataset, title="Match"
    )
    CitationFactory(dataset=dataset, title="Excluded by search")
    CitationValidationFactory(citation=citations[0], stage=stage)
    CitationValidationFactory(citation=citations[1], stage=stage)
    for citation in (citations[1], citations[2]):
        result_factory(
            citation=citation,
            question=question,
            status=ScreeningResultStatus.COMPLETED,
        )

    with patch_rules(can_access_review=True):
        responses = [
            vanilla_client.get(reverse(route, args=[review.pk]), params)
            for route, params in [
                (page_route, {"search": "Match"}),
                (partial_route, {"search": "Match", "page": 2}),
                (page_route, {"search": "No results"}),
            ]
        ]

    for response, expected in zip(
        responses, [("2", "1", "8")] * 2 + [("0", "0", "0")]
    ):
        assert response.status_code == 200
        soup = soup_from_str(response.content)
        progress = soup.find(id=f"{stage}-filtered-screening-progress")
        assert (
            tuple(value.get_text() for value in progress.select("dd"))
            == expected
        )
        expected_colors = []
        if expected[0] != "0":
            expected_colors = ["bg-success", "bg-warning", "bg-secondary"]
        assert [
            bar["class"][-1] for bar in progress.select(".progress-bar")
        ] == expected_colors
