from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from my_app.models import (
    Citation,
    CitationDataset,
    CitationSource,
    ImportRequest,
    ProspectiveCitation,
)
from my_app.services.citation_deduplication import (
    confident_duplicates,
    group_match_pairs,
    possible_match_pairs,
)
from my_app.services.upload_citation_dataset_service import (
    CitationDatasetImporter,
    append_citations,
)

Decision = ProspectiveCitation.Decision
Status = ImportRequest.Status


@transaction.atomic
def stage_file_import(
    review,
    user,
    filename,
    source,
    mappings,
    *,
    deduplication=ImportRequest.Deduplication.AUTOMATIC_AND_MANUAL,
):
    from my_app.tasks.file_citation_import import review_file_import

    columns, rows = CitationDatasetImporter(review, source, mappings).prepare()
    dataset, _ = CitationDataset.objects.get_or_create(review=review)
    batch = ImportRequest.objects.create(
        review=review,
        dataset=dataset,
        requester=user,
        filename=filename,
        deduplication=deduplication,
        file_columns=columns,
    )
    ProspectiveCitation.objects.bulk_create(
        [
            ProspectiveCitation(
                request=batch, source=CitationSource.MANUAL_CSV, **row
            )
            for row in rows
        ],
        batch_size=500,
    )

    def enqueue():
        try:
            review_file_import.enqueue(batch.pk)
        except Exception:
            mark_failed(batch.pk)
            raise

    transaction.on_commit(enqueue, robust=True)
    return batch


def mark_failed(batch_id):
    ImportRequest.objects.filter(
        pk=batch_id, status__in=[Status.PENDING, Status.RUNNING]
    ).update(status=Status.FAILED, updated_at=timezone.now())


def mark_confident_duplicates(batch):
    rows = batch.prospective_citations.all()
    matches = list(confident_duplicates(batch, rows))
    rows.filter(pk__in=[pair.left.pk for pair in matches]).update(
        is_machine_identified_duplicate=True, decision=None
    )
    return matches


@transaction.atomic
def prepare_file_review(batch_id):
    batch = (
        ImportRequest.objects.select_for_update()
        .filter(pk=batch_id, status=Status.RUNNING)
        .first()
    )
    if batch is None:
        return
    automatic_matches = []
    if batch.removes_confident_duplicates:
        automatic_matches = mark_confident_duplicates(batch)
    suspected_matches = []
    if batch.reviews_possible_duplicates:
        suspected_matches = list(possible_match_pairs(batch))

    pending = {pair.left.pk for pair in suspected_matches}
    pending.update(
        pair.right.pk
        for pair in suspected_matches
        if isinstance(pair.right, ProspectiveCitation)
    )
    batch.prospective_citations.filter(pk__in=pending).update(
        decision=Decision.PENDING
    )

    groups = [
        sorted(
            (
                pair.left.pk,
                isinstance(pair.right, Citation),
                pair.right.pk,
                pair.reason,
            )
            for pair in group
        )
        for group in group_match_pairs(
            [*automatic_matches, *suspected_matches]
        )
    ]
    groups.sort(key=lambda group: group[0])
    batch.match_groups = groups
    batch.status = Status.READY
    batch.save(update_fields=["match_groups", "status", "updated_at"])


@transaction.atomic
def confirm_file_import(batch_id):
    batch = ImportRequest.objects.select_for_update().get(pk=batch_id)
    if batch.status == Status.IMPORTED:
        return True
    rows = batch.prospective_citations.all()
    if (
        batch.status != Status.READY
        or rows.filter(decision=Decision.PENDING).exists()
    ):
        return False

    dataset = CitationDataset.objects.select_for_update().get(
        pk=batch.dataset_id
    )
    kept_rows = rows.filter(
        Q(decision=Decision.KEEP)
        | Q(decision__isnull=True, is_machine_identified_duplicate=False),
    )
    kept = list(
        kept_rows.order_by("id").values("title", "abstract", "doi", "data")
    )
    if kept:
        append_citations(
            dataset,
            batch.file_columns,
            kept,
            request=batch,
            source=CitationSource.MANUAL_CSV,
        )
    kept_rows.delete()
    batch.status = Status.IMPORTED
    batch.save(update_fields=["status", "updated_at"])
    return True
