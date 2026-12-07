from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from phac_aspc.rules import patch_rules

from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningResultFactory,
    L2ScreeningQuestionFactory,
    L2ScreeningResultFactory,
)
from my_app.models import ScreeningResultStatus


@pytest.mark.view
@pytest.mark.parametrize(
    ("stage", "question_factory", "result_factory"),
    [
        ("l1", L1ScreeningQuestionFactory, L1ScreeningResultFactory),
        ("l2", L2ScreeningQuestionFactory, L2ScreeningResultFactory),
    ],
)
@pytest.mark.parametrize("partial", [False, True])
def test_screening_list_query_count_is_constant(
    vanilla_client, stage, question_factory, result_factory, partial
):
    dataset = CitationDatasetFactory()
    review = dataset.review
    question = question_factory(review=review)
    route_name = f"{stage}_citations_list"
    headers = {}
    if partial:
        route_name += "_partial"
        headers["HX-Request"] = "true"
    url = reverse(route_name, args=[review.id])

    first_row = CitationFactory(dataset=dataset)
    result_factory(
        citation=first_row,
        question=question,
        status=ScreeningResultStatus.PENDING,
    )

    with patch_rules(can_access_review=True):
        with CaptureQueriesContext(connection) as single_queries:
            single_response = vanilla_client.get(url, headers=headers)
        more_rows = CitationFactory.create_batch(4, dataset=dataset)
        with CaptureQueriesContext(connection) as multiple_queries:
            multiple_response = vanilla_client.get(url, headers=headers)

    assert single_response.status_code == multiple_response.status_code == 200
    for row in [first_row, *more_rows]:
        assert (
            f'id="{stage}-screening-row-{row.id}"'.encode()
            in multiple_response.content
        )
    assert len(multiple_queries) == len(single_queries)
