from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

import pytest

from my_app.services.data_providers import (
    EuropePMCProvider,
    ProviderCitation,
    ProviderError,
    ProviderResults,
    PubMedProvider,
    ScopusProvider,
)


@pytest.mark.parametrize(
    ("command", "provider", "query"),
    [
        ("check_pubmed", PubMedProvider, "33782057[pmid]"),
        ("check_scopus", ScopusProvider, "DOI(10.1136/bmj.n71)"),
        ("check_europepmc", EuropePMCProvider, "EXT_ID:33782057 AND SRC:MED"),
    ],
)
def test_provider_check_fetches_reference(
    command, provider, query, monkeypatch
):
    monkeypatch.setenv("SCOPUS_API_KEY", "example-api-key")
    monkeypatch.setenv("SCOPUS_INST_TOKEN", "example-token")
    monkeypatch.setenv("NCBI_API_KEY", "example-ncbi-key")
    output = StringIO()
    results = ProviderResults(1, [ProviderCitation("id", "Title")])
    with patch.object(provider, "search", return_value=results) as search:
        call_command(command, stdout=output)
    search.assert_called_once_with(query)
    assert "check passed" in output.getvalue()
    assert "example-" not in output.getvalue()


def test_scopus_check_requires_api_key(monkeypatch):
    monkeypatch.delenv("SCOPUS_API_KEY", raising=False)
    with (
        patch.object(ScopusProvider, "search") as search,
        pytest.raises(CommandError, match="SCOPUS_API_KEY"),
    ):
        call_command("check_scopus")
    search.assert_not_called()


def test_provider_check_reports_http_error():
    with (
        patch.object(
            EuropePMCProvider, "search", side_effect=ProviderError("HTTP 429")
        ),
        pytest.raises(CommandError, match="HTTP 429"),
    ):
        call_command("check_europepmc")
