from unittest.mock import Mock, patch

import pytest

from my_app.model_factories import CitationDatasetFactory, CitationFactory
from my_app.models import Citation, ImportRequest, ProspectiveCitation
from my_app.services.citation_deduplication import find_possible_matches
from my_app.services.citation_import import (
    enqueue_citation_import,
    fetch_and_stage_citations,
)
from my_app.services.data_providers import (
    EuropePMCProvider,
    ProviderCitation,
    ProviderError,
    ProviderResults,
    PubMedProvider,
    ScopusProvider,
)


def test_citation_import_stages_and_deduplicates(
    django_capture_on_commit_callbacks,
):
    dataset = CitationDatasetFactory()
    existing = CitationFactory(
        dataset=dataset, doi="10.1234/existing", title="Same title"
    )
    CitationFactory(doi="10.1234/new")
    with patch("my_app.tasks.citation_import.fetch_citation_import") as task:
        with django_capture_on_commit_callbacks(execute=True):
            request = enqueue_citation_import(
                " asthma ",
                pubmed=True,
                scopus=True,
                europepmc=False,
                user=None,
                review=dataset.review,
            )
        task.enqueue.assert_called_once_with(request.pk)

    pubmed = ProviderResults(
        3,
        [
            ProviderCitation(
                "1", "Existing", doi="https://doi.org/10.1234/EXISTING"
            ),
            ProviderCitation(
                "2", "New", doi="10.1234/new", data={"pmid": "2"}
            ),
            ProviderCitation("3", "Same title!", doi="10.1234/different"),
        ],
    )
    scopus = ProviderResults(
        2,
        [
            ProviderCitation("s2", "New", data={"pmid": "2"}),
            ProviderCitation(
                "s3", "New", doi="10.1234/conflicting", data={"pmid": "2"}
            ),
        ],
    )
    with (
        patch(
            "my_app.services.data_providers.PubMedProvider.search",
            return_value=pubmed,
        ) as search,
        patch(
            "my_app.services.data_providers.ScopusProvider.search",
            return_value=scopus,
        ),
    ):
        fetch_and_stage_citations(request.pk)
        fetch_and_stage_citations(request.pk)
        search.assert_called_once_with("asthma")

    request.refresh_from_db()
    assert request.status == ImportRequest.Status.READY
    assert request.provider_results == {
        "pubmed": {"hits": 3, "fetched": 3, "duplicates_removed": 1},
        "scopus": {"hits": 2, "fetched": 2, "duplicates_removed": 1},
    }
    rows = {
        row.external_id: row for row in request.prospective_citations.all()
    }
    assert set(rows) == {"2", "3", "s3"}
    assert find_possible_matches(request) == {
        rows["2"]: {rows["s3"]},
        rows["3"]: {existing},
        rows["s3"]: {rows["2"]},
    }
    assert list(Citation.objects.filter(dataset=dataset)) == [existing]


def test_failed_provider_preserves_progress_without_staging():
    dataset = CitationDatasetFactory()
    request = ImportRequest.objects.create(
        dataset=dataset,
        review=dataset.review,
        search="asthma",
        pubmed=True,
        scopus=True,
    )
    with (
        patch(
            "my_app.services.data_providers.PubMedProvider.search",
            return_value=ProviderResults(
                1, [ProviderCitation("1", "Example")]
            ),
        ),
        patch(
            "my_app.services.data_providers.ScopusProvider.search",
            side_effect=ProviderError("HTTP 429"),
        ),
        pytest.raises(ProviderError, match="HTTP 429"),
    ):
        fetch_and_stage_citations(request.pk)

    request.refresh_from_db()
    assert request.status == ImportRequest.Status.FAILED
    assert request.provider_results == {
        "pubmed": {"hits": 1, "fetched": 1},
        "scopus": {"error": "HTTP 429"},
    }
    assert not ProspectiveCitation.objects.filter(request=request).exists()


def test_pubmed_uses_search_history_to_fetch_citations():
    search_response = Mock()
    search_response.json.return_value = {
        "esearchresult": {"count": "1", "querykey": "1", "webenv": "history"}
    }
    fetch_response = Mock(
        content=b"""<PubmedArticleSet><PubmedArticle>
          <MedlineCitation><PMID>42</PMID><Article>
            <ArticleTitle>A <i>formatted</i> title</ArticleTitle>
            <Abstract><AbstractText>An abstract</AbstractText></Abstract>
          </Article></MedlineCitation>
          <PubmedData><ArticleIdList><ArticleId IdType="doi">10.1234/article</ArticleId>
          </ArticleIdList></PubmedData>
        </PubmedArticle></PubmedArticleSet>"""
    )
    provider = PubMedProvider()
    with patch.object(
        provider, "request", side_effect=[search_response, fetch_response]
    ) as request:
        results = provider.search("asthma")

    assert request.call_args.kwargs["data"]["WebEnv"] == "history"
    assert results == ProviderResults(
        1,
        [
            ProviderCitation(
                "42",
                "A formatted title",
                "An abstract",
                "10.1234/article",
                {"pmid": "42"},
            )
        ],
    )


def test_europe_pmc_uses_cursor_for_next_page():
    provider = EuropePMCProvider()
    first = Mock()
    first.json.return_value = {
        "hitCount": 2,
        "nextCursorMark": "next",
        "resultList": {
            "result": [
                {"source": "MED", "id": "42", "pmid": "42", "title": "First"}
            ]
        },
    }
    second = Mock()
    second.json.return_value = {
        "hitCount": 2,
        "resultList": {
            "result": [{"source": "PPR", "id": "42", "title": "Second"}]
        },
    }
    with patch.object(
        provider, "request", side_effect=[first, second]
    ) as request:
        results = provider.search("asthma")

    assert request.call_args.kwargs["params"]["cursorMark"] == "next"
    assert [citation.external_id for citation in results.citations] == [
        "MED:42",
        "PPR:42",
    ]


def test_scopus_fetches_complete_results_with_api_key(monkeypatch):
    monkeypatch.setenv("SCOPUS_API_KEY", "test-key")
    response = Mock()
    response.json.return_value = {
        "search-results": {
            "opensearch:totalResults": "1",
            "entry": [
                {
                    "eid": "eid",
                    "dc:title": "Title",
                    "dc:description": "Abstract",
                    "prism:doi": "10.1234/article",
                    "pubmed-id": "42",
                }
            ],
        }
    }
    provider = ScopusProvider()
    with patch.object(provider, "request", return_value=response) as request:
        results = provider.search("TITLE(asthma)")

    assert request.call_args.kwargs["params"]["view"] == "COMPLETE"
    assert request.call_args.kwargs["headers"]["X-ELS-APIKey"] == "test-key"
    assert results == ProviderResults(
        1,
        [
            ProviderCitation(
                "eid",
                "Title",
                "Abstract",
                "10.1234/article",
                {"pmid": "42", "authors": ""},
            )
        ],
    )
