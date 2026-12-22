import logging
from dataclasses import asdict

from django.db import transaction
from django.utils import timezone

from my_app.models import CitationDataset, ImportRequest, ProspectiveCitation
from my_app.services.citation_deduplication import delete_confident_duplicates
from my_app.services.data_providers import (
    EuropePMCProvider,
    ProviderError,
    PubMedProvider,
    ScopusProvider,
)

logger = logging.getLogger(__name__)

PROVIDERS = (PubMedProvider, ScopusProvider, EuropePMCProvider)


def enqueue_citation_import(
    query, *, pubmed, scopus, europepmc, user, dataset=None, review=None
):
    from my_app.tasks.citation_import import fetch_citation_import

    query = query.strip()
    if not query or not (pubmed or scopus or europepmc):
        raise ValueError("A query and at least one provider are required")
    if dataset is None:
        if review is None:
            raise ValueError("A dataset or review is required")
        dataset = CitationDataset.objects.get(review=review)
    if review is not None and dataset.review_id != review.pk:
        raise ValueError("The dataset does not belong to the review")

    request = ImportRequest.objects.create(
        review_id=dataset.review_id,
        dataset=dataset,
        search=query,
        pubmed=pubmed,
        scopus=scopus,
        europepmc=europepmc,
        requester=user,
    )

    def enqueue():
        try:
            fetch_citation_import.enqueue(request.pk)
        except Exception:
            ImportRequest.objects.filter(
                pk=request.pk, status=ImportRequest.Status.PENDING
            ).update(
                status=ImportRequest.Status.FAILED, updated_at=timezone.now()
            )
            raise

    transaction.on_commit(enqueue)
    return request


def fetch_and_stage_citations(request_id):
    pending = ImportRequest.objects.filter(
        pk=request_id, status=ImportRequest.Status.PENDING
    )
    if not pending.update(
        status=ImportRequest.Status.RUNNING, updated_at=timezone.now()
    ):
        return
    request = ImportRequest.objects.filter(pk=request_id).first()
    if request is None:
        return

    source = None
    try:
        rows = []
        for provider_class in PROVIDERS:
            source = provider_class.source
            if not getattr(request, source):
                continue
            results = provider_class().search(request.search)
            request.provider_results[source] = {
                "hits": results.total,
                "fetched": len(results.citations),
            }
            ImportRequest.objects.filter(pk=request_id).update(
                provider_results=request.provider_results,
                updated_at=timezone.now(),
            )
            rows.extend(
                ProspectiveCitation(
                    request=request, source=source, **asdict(citation)
                )
                for citation in results.citations
            )

        source = None
        with transaction.atomic():
            request = ImportRequest.objects.select_for_update().get(
                pk=request_id
            )
            ProspectiveCitation.objects.bulk_create(rows, batch_size=500)
            removed = delete_confident_duplicates(request)
            for provider, counts in request.provider_results.items():
                counts["duplicates_removed"] = removed.get(provider, 0)
            request.status = ImportRequest.Status.READY
            request.save(
                update_fields=["provider_results", "status", "updated_at"]
            )
    except Exception as exc:
        message = "Citation import failed"
        if isinstance(exc, ProviderError):
            message = str(exc)
        request.provider_results.setdefault(source or "import", {})[
            "error"
        ] = message
        ImportRequest.objects.filter(pk=request_id).update(
            provider_results=request.provider_results,
            status=ImportRequest.Status.FAILED,
            updated_at=timezone.now(),
        )
        # Provider exceptions can include URLs containing credentials or query text.
        logger.error(
            "Citation import %s failed (%s)", request_id, type(exc).__name__
        )
        raise ProviderError(message) from None
