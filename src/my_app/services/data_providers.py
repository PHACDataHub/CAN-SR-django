import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from xml.etree import ElementTree

import requests

from my_app.models import CitationSource


class ProviderError(Exception):
    pass


@dataclass
class ProviderCitation:
    external_id: str
    title: str
    abstract: str = ""
    doi: str = ""
    data: dict = field(default_factory=dict)


@dataclass
class ProviderResults:
    total: int
    citations: list[ProviderCitation]


class DataProvider(ABC):
    source: CitationSource
    timeout = 30

    @abstractmethod
    def search(self, query: str) -> ProviderResults:
        """Return normalized citations and the provider's total hit count."""

    def request(self, method, url, **kwargs):
        try:
            response = requests.request(
                method, url, timeout=self.timeout, **kwargs
            )
            response.raise_for_status()
        except requests.HTTPError as exc:
            raise ProviderError(f"HTTP {exc.response.status_code}") from None
        except requests.RequestException:
            raise ProviderError("Network request failed") from None
        return response


def require_page(page, remaining):
    if remaining and not page:
        raise ProviderError("Provider returned an incomplete result set")


class PubMedProvider(DataProvider):
    source = CitationSource.PUBMED
    base_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    def search(self, query):
        params = {"db": "pubmed"}
        if api_key := os.getenv("NCBI_API_KEY"):
            params["api_key"] = api_key
        search = self.request(
            "POST",
            f"{self.base_url}/esearch.fcgi",
            data={
                **params,
                "term": query,
                "retmode": "json",
                "retmax": 0,
                "usehistory": "y",
            },
        ).json()["esearchresult"]
        if search.get("errorlist") or search.get("ERROR"):
            raise ProviderError("PubMed rejected the search query")
        total = int(search["count"])
        if total > 10_000:
            raise ProviderError(
                "PubMed searches over 10,000 hits require a narrower query"
            )
        citations = []
        for offset in range(0, total, 200):
            response = self.request(
                "POST",
                f"{self.base_url}/efetch.fcgi",
                data={
                    **params,
                    "query_key": search["querykey"],
                    "WebEnv": search["webenv"],
                    "retstart": offset,
                    "retmax": 200,
                    "retmode": "xml",
                },
            )
            root = ElementTree.fromstring(response.content)
            for article in root.findall("./PubmedArticle") + root.findall(
                "./PubmedBookArticle"
            ):
                citations.append(self.parse_article(article))
        if len(citations) != total:
            raise ProviderError("PubMed returned an incomplete result set")
        return ProviderResults(total, citations)

    def parse_article(self, article):
        record = article.find("MedlineCitation")
        if record is None:
            record = article.find("BookDocument")
        pmid = record.findtext("PMID", "")
        title = record.find(".//ArticleTitle")
        abstract = "\n".join(
            "".join(section.itertext())
            for section in record.findall(".//Abstract/AbstractText")
        )
        doi = article.findtext(".//ArticleId[@IdType='doi']", "")
        return ProviderCitation(
            pmid,
            "".join(title.itertext()) if title is not None else "",
            abstract,
            doi,
            {"pmid": pmid},
        )


class EuropePMCProvider(DataProvider):
    source = CitationSource.EUROPEPMC
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

    def search(self, query):
        citations = []
        cursor = "*"
        while True:
            payload = self.request(
                "GET",
                self.url,
                params={
                    "query": query,
                    "format": "json",
                    "resultType": "core",
                    "pageSize": 200,
                    "cursorMark": cursor,
                },
            ).json()
            total = int(payload["hitCount"])
            page = payload["resultList"]["result"]
            require_page(page, total > len(citations))
            citations.extend(self.parse_article(article) for article in page)
            if len(citations) >= total:
                return ProviderResults(total, citations)
            next_cursor = payload.get("nextCursorMark")
            if not next_cursor or next_cursor == cursor:
                raise ProviderError(
                    "Europe PMC returned an incomplete result set"
                )
            cursor = next_cursor

    def parse_article(self, article):
        return ProviderCitation(
            f'{article["source"]}:{article["id"]}',
            article.get("title") or "",
            article.get("abstractText") or "",
            article.get("doi") or "",
            {
                "pmid": article.get("pmid") or "",
                "authors": article.get("authorString") or "",
            },
        )


class ScopusProvider(DataProvider):
    source = CitationSource.SCOPUS
    url = "https://api.elsevier.com/content/search/scopus"

    def search(self, query):
        api_key = os.getenv("SCOPUS_API_KEY")
        if not api_key:
            raise ProviderError("Scopus API key is missing")
        headers = {"Accept": "application/json", "X-ELS-APIKey": api_key}
        if token := os.getenv("SCOPUS_INST_TOKEN"):
            headers["X-ELS-Insttoken"] = token
        citations = []
        cursor = "*"
        while True:
            payload = self.request(
                "GET",
                self.url,
                headers=headers,
                params={
                    "query": query,
                    "view": "COMPLETE",
                    "count": 25,
                    "cursor": cursor,
                },
            ).json()["search-results"]
            total = int(payload["opensearch:totalResults"])
            if total == 0:
                return ProviderResults(0, [])
            page = payload.get("entry") or []
            require_page(page, total > len(citations))
            citations.extend(self.parse_article(article) for article in page)
            if len(citations) >= total:
                return ProviderResults(total, citations)
            next_cursor = payload.get("cursor", {}).get("@next")
            if not next_cursor or next_cursor == cursor:
                raise ProviderError("Scopus returned an incomplete result set")
            cursor = next_cursor

    def parse_article(self, article):
        return ProviderCitation(
            article["eid"],
            article.get("dc:title") or "",
            article.get("dc:description") or "",
            article.get("prism:doi") or "",
            {
                "pmid": article.get("pubmed-id") or "",
                "authors": article.get("dc:creator") or "",
            },
        )
