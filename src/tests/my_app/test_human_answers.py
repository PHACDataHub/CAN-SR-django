from django.db import IntegrityError, transaction

import pytest

from my_app.model_factories import (
    L1HumanAnswerFactory,
    L2HumanAnswerFactory,
    ParameterHumanAnswerFactory,
)
from my_app.models import ParameterExtractionResult


@pytest.mark.parametrize(
    "factory",
    [L1HumanAnswerFactory, L2HumanAnswerFactory, ParameterHumanAnswerFactory],
)
def test_human_answers_are_unique_per_citation_and_question(factory):
    answer = factory()
    with pytest.raises(IntegrityError), transaction.atomic():
        factory(citation=answer.citation, question=answer.question, user=None)


def test_parameter_result_has_no_human_answer_fields():
    result = ParameterExtractionResult()

    assert not hasattr(result, "human_found")
    assert not hasattr(result, "human_value")
