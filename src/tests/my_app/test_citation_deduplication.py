import pytest

from my_app.model_factories import CitationDatasetFactory, CitationFactory
from my_app.models import ImportRequest, ProspectiveCitation
from my_app.services.citation_deduplication import (
    delete_confident_duplicates,
    find_possible_match_groups,
    find_possible_matches,
)


@pytest.fixture
def import_request():
    dataset = CitationDatasetFactory()
    return ImportRequest.objects.create(
        dataset=dataset, review=dataset.review, search="test", pubmed=True
    )


@pytest.mark.parametrize(
    "left,right,left_data,right_data,expected",
    [
        ("Ｃafé—study!", "café study", {}, {}, True),
        (
            "Vaccine uptake among older adults",
            "Vaccine uptake among older adults: a cohort study",
            {},
            {},
            True,
        ),
        (
            "Vaccine uptake among older adults",
            "Vaccne uptake among older adults",
            {},
            {},
            True,
        ),
        (
            "Vaccine uptake among older adults",
            "Vaccine uptake among older adult populations",
            {},
            {},
            False,
        ),
        (
            "Vaccine uptake among older adults",
            "Vaccine uptake among older adult populations",
            {"Author": "Lee", "Year": 2020},
            {"authors": "Lee", "year": "2020"},
            True,
        ),
        (
            "Vaccine uptake among older adults",
            "Vaccine uptake among older adult populations",
            {"Author": "Lee", "Year": 2020},
            {"authors": "Lee", "year": "2022"},
            False,
        ),
        (
            "Vaccine uptake among older adults",
            "Hospital admission trends among older adults",
            {},
            {},
            False,
        ),
        ("", "", {}, {}, False),
    ],
)
def test_title_suggestions(
    import_request, left, right, left_data, right_data, expected
):
    final = CitationFactory(
        dataset=import_request.dataset, title=right, data=right_data
    )
    staged = ProspectiveCitation.objects.create(
        request=import_request, source="pubmed", title=left, data=left_data
    )
    assert not delete_confident_duplicates(import_request)
    assert find_possible_matches(import_request) == (
        {staged: {final}} if expected else {}
    )


def test_groups_preserve_direct_matches_and_dataset_scope(
    import_request, django_assert_num_queries
):
    first = ProspectiveCitation.objects.create(
        request=import_request,
        source="pubmed",
        title="Longitudinal study of vaccine uptake",
    )
    middle = ProspectiveCitation.objects.create(
        request=import_request,
        source="scopus",
        title="Longitudinal study of vaccine uptake: analysis of a cohort",
        doi="10.1234/report",
        data={"pmid": "42"},
    )
    last = CitationFactory(
        dataset=import_request.dataset,
        title="Unrelated title",
        doi="10.1234/report",
        data={"pmid": "43"},
    )
    CitationFactory(title=first.title)
    other_request = ImportRequest.objects.create(
        dataset=import_request.dataset,
        review=import_request.review,
        search="other",
    )
    ProspectiveCitation.objects.create(
        request=other_request, source="pubmed", title=first.title
    )

    assert not delete_confident_duplicates(import_request)
    with django_assert_num_queries(2):
        groups = find_possible_match_groups(import_request)
    assert len(groups) == 1
    assert {(pair.left, pair.right, pair.reason) for pair in groups[0]} == {
        (first, middle, "similar_title"),
        (middle, last, "shared_identifier"),
    }
    assert find_possible_matches(import_request) == {
        first: {middle},
        middle: {first, last},
    }


def test_title_and_identifier_conflicts_stay_staged(import_request):
    final = CitationFactory(
        dataset=import_request.dataset,
        title="Same research report",
        doi="10.1234/report-a",
        data={"pmid": "1"},
    )
    staged = ProspectiveCitation.objects.create(
        request=import_request,
        source="pubmed",
        title=final.title,
        doi="10.1234/report-b",
        data={"pmid": "2"},
    )
    duplicate = ProspectiveCitation.objects.create(
        request=import_request,
        source="europepmc",
        title="Metadata from another source",
        doi="https://doi.org/10.1234/REPORT-A",
    )
    assert delete_confident_duplicates(import_request) == {"europepmc": 1}
    assert not ProspectiveCitation.objects.filter(pk=duplicate.pk).exists()
    assert find_possible_matches(import_request) == {staged: {final}}
