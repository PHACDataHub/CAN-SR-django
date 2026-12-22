from django.db import transaction
from django.utils import timezone

from my_app.models import (
    Citation,
    CitationDataset,
    CitationSource,
    ImportRequest,
    ProspectiveCitation,
)
from my_app.services.citation_deduplication import (
    delete_confident_duplicates,
    find_possible_match_groups,
)
from my_app.services.upload_citation_dataset_service import (
    CitationDatasetImporter,
    append_citations,
)

Decision = ProspectiveCitation.Decision
Status = ImportRequest.Status


@transaction.atomic
def stage_file_import(review, user, filename, source, mappings):
    from my_app.tasks.file_citation_import import review_file_import

    columns, rows = CitationDatasetImporter(review, source, mappings).prepare()
    dataset, _ = CitationDataset.objects.get_or_create(review=review)
    batch = ImportRequest.objects.create(
        review=review,
        dataset=dataset,
        requester=user,
        filename=filename,
        file_columns=columns,
        file_counts={"uploaded": len(rows)},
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


@transaction.atomic
def prepare_file_review(batch_id):
    batch = (
        ImportRequest.objects.select_for_update()
        .filter(pk=batch_id, status=Status.RUNNING)
        .first()
    )
    if batch is None:
        return
    removed = delete_confident_duplicates(batch)
    groups = [
        sorted(
            [
                (
                    pair.left.pk,
                    isinstance(pair.right, Citation),
                    pair.right.pk,
                    pair.reason,
                )
                for pair in group
            ]
        )
        for group in find_possible_match_groups(batch)
    ]
    groups.sort(key=lambda group: group[0])
    pending = {left for group in groups for left, _, _, _ in group}
    pending.update(
        right
        for group in groups
        for _, existing, right, _ in group
        if not existing
    )
    batch.prospective_citations.filter(pk__in=pending).update(
        decision=Decision.PENDING
    )
    batch.match_groups = groups
    batch.file_counts["automatic"] = sum(removed.values())
    batch.status = Status.READY
    batch.save(
        update_fields=["match_groups", "file_counts", "status", "updated_at"]
    )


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
    marked = rows.filter(decision=Decision.DUPLICATE).count()
    rows.filter(decision=Decision.DUPLICATE).delete()
    # The dataset may have changed while the user was reviewing the file.
    removed = delete_confident_duplicates(batch)
    kept = list(rows.order_by("id").values("title", "abstract", "doi", "data"))
    if kept:
        append_citations(
            dataset,
            batch.file_columns,
            kept,
            request=batch,
            source=CitationSource.MANUAL_CSV,
        )
    rows.all().delete()
    batch.file_counts["automatic"] += sum(removed.values())
    batch.file_counts.update(marked=marked, imported=len(kept))
    batch.status = Status.IMPORTED
    batch.save(update_fields=["file_counts", "status", "updated_at"])
    return True
