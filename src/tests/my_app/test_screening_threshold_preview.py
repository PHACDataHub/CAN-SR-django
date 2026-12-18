from unittest.mock import patch

from django.urls import reverse

import pytest
from phac_aspc.rules import patch_rules

from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    ReviewFactory,
)
from tests.my_app.test_citation_ai_status import layer, make_result
from tests.utils_for_testing import soup_from_str


@pytest.mark.view
def test_threshold_preview_blanks_precedence_and_pagination(
    vanilla_client, layer
):
    dataset = CitationDatasetFactory(
        review__confidence=0.7, review__disable_filtering=True
    )
    review = dataset.review
    inherited = layer.question_factory(review=review)
    explicit = layer.question_factory(review=review, confidence=0.75)
    citations = CitationFactory.create_batch(2, dataset=dataset)
    for citation in citations:
        make_result(layer, citation, inherited, confidence=0.8)
        make_result(layer, citation, explicit, confidence=0.8)

    stage = layer.annotation_field[:2]
    url = reverse(f"{stage}_threshold_preview", args=[review.pk])
    data = {
        "confidence": "0.7",
        "questions-TOTAL_FORMS": "2",
        "questions-INITIAL_FORMS": "2",
        "questions-0-question_id": inherited.pk,
        "questions-0-confidence": "",
        "questions-1-question_id": explicit.pk,
        "questions-1-confidence": "0.75",
    }

    with patch_rules(can_access_review=False):
        assert vanilla_client.get(url).status_code == 403
    with (
        patch_rules(can_access_review=True),
        patch(
            "my_app.views.screening.threshold_preview.ThresholdPreviewView.paginate_by",
            1,
        ),
    ):
        initial = soup_from_str(vanilla_client.get(url).content)
        assert initial.select_one("input[name=confidence]")["value"] == "0.7"
        assert (
            initial.select_one("input[name=questions-0-confidence]").get(
                "value", ""
            )
            == ""
        )
        assert (
            initial.select_one("input[name=questions-1-confidence]")["value"]
            == "0.75"
        )

        data["questions-0-confidence"] = "0.8"
        data["confidence"] = ""
        retained = soup_from_str(vanilla_client.get(url, data).content)
        assert not retained.select("#ambiguous-citations tbody tr")

        data["questions-1-confidence"] = ""
        cleared = soup_from_str(vanilla_client.get(url, data).content)
        counts_table = cleared.select_one(".table-striped.table-hover")
        assert [th.get_text() for th in counts_table.select("thead th")] == [
            "Status",
            "Current",
            "New thresholds",
            "Change",
        ]
        assert [
            row.th.get_text()
            for row in counts_table.select("tbody tr.fw-bold")
        ] == ["Needs human review"]
        rows = {
            row.th.get_text(): [cell.get_text() for cell in row.select("td")]
            for row in counts_table.select("tbody tr")
        }
        assert rows["Confidently included"] == ["2", "0", "-2 (100%)"]
        assert rows["Needs human review"] == ["0", "2", "+2 (—)"]
        nav = cleared.select_one("#ambiguous-citations nav")
        assert [a.get_text() for a in nav.select("a")] == ["Next"]
        response = vanilla_client.get(
            nav.a["href"], HTTP_HX_TARGET="ambiguous-citations"
        )
        fragment = soup_from_str(response.content)
        assert fragment.select_one("h1") is None
        assert "Page 2 of 2" in fragment.get_text()
        assert fragment.select_one("tbody a")["href"] == reverse(
            f"{stage}_citation_detail", args=[review.pk, citations[1].pk]
        )

    explicit.refresh_from_db()
    assert explicit.confidence == 0.75


@pytest.mark.view
def test_unset_review_confidence_uses_placeholder(vanilla_client, layer):
    review = ReviewFactory(confidence=None)
    stage = layer.annotation_field[:2]

    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            reverse(f"{stage}_threshold_preview", args=[review.pk])
        )

    soup = soup_from_str(response.content)
    confidence = soup.select_one("input[name=confidence]")
    assert confidence.get("value", "") == ""
    assert confidence["placeholder"] == "0.9"
    link = soup.find("a", string="Questions can be modified here.")
    assert link["href"] == (
        reverse("screening_criteria", args=[review.pk])
        + f"#{stage}formsetadapter-section"
    )


def create_threshold_preview_review():
    from my_app.model_factories import (
        L1ScreeningQuestionFactory,
        L1ScreeningQuestionOptionFactory,
        L1ScreeningResultFactory,
    )
    from my_app.models import L1CriticalScreeningResult
    from tests.my_app.test_citation_ai_status import ScreeningLayer

    dataset = CitationDatasetFactory(
        review__title="Community health interventions",
        review__confidence=0.7,
        review__disable_filtering=True,
    )
    inherited = L1ScreeningQuestionFactory(
        review=dataset.review,
        question_text="Does the study evaluate a community health intervention?",
    )
    explicit = L1ScreeningQuestionFactory(
        review=dataset.review,
        question_text="Does the study report health outcomes?",
        confidence=0.75,
    )
    l1 = ScreeningLayer(
        L1ScreeningQuestionFactory,
        L1ScreeningQuestionOptionFactory,
        L1ScreeningResultFactory,
        L1CriticalScreeningResult,
        "add_l1_ai_status",
        "l1_ai_status",
    )
    for index, title in enumerate(
        (
            "School-based nutrition education",
            "Community walking groups for older adults",
            "Access to preventive screening in rural communities",
            "Peer support for smoking cessation",
            "Community delivery of seasonal influenza vaccines",
        )
    ):
        citation = CitationFactory(dataset=dataset, title=title)
        make_result(l1, citation, inherited, confidence=0.8)
        confidence = 0.86
        if index < 2:
            confidence = 0.95
        make_result(
            l1,
            citation,
            explicit,
            confidence=confidence,
            critical_confidence=confidence,
        )
    return dataset.review
