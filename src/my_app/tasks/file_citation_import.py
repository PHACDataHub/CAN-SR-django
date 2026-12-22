from django.tasks import task
from django.utils import timezone

from my_app.models import ImportRequest
from my_app.services.file_citation_import import (
    mark_failed,
    prepare_file_review,
)


@task
def review_file_import(batch_id):
    status = ImportRequest.Status
    if not ImportRequest.objects.filter(
        pk=batch_id, status=status.PENDING
    ).update(status=status.RUNNING, updated_at=timezone.now()):
        return
    try:
        prepare_file_review(batch_id)
    except Exception:
        mark_failed(batch_id)
        raise
