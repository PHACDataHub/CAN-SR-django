from functools import partial

from django.db import transaction
from django.tasks import Task

from my_app.models import (
    Document,
    FigureExtractionResult,
    Phase2CitationWorkflowRequest,
    TextExtractionResult,
)
from my_app.models.workflow import Phase2TaskLink
from my_app.services.task_cancellation import (
    current_cancellation_generation_id,
)
from my_app.services.workflow_task_links import attach_task
from shortcuts import logger


class QueueProcessDocumentService:
    """Queue missing text/figure extractions independently; callers check completion."""

    def __init__(
        self,
        document: Document,
        *,
        workflow_request: Phase2CitationWorkflowRequest | None = None,
        review_id: int | None = None,
        task_priority: int = 0,
    ) -> None:
        self.document = document
        self.workflow_request = workflow_request
        self.review_id = review_id
        self.task_priority = task_priority

    def perform(self) -> tuple[TextExtractionResult, FigureExtractionResult]:
        from my_app.tasks.figure_extraction_task import (
            process_figure_extraction,
        )
        from my_app.tasks.text_extraction_task import (
            process_text_extraction_result,
        )

        with transaction.atomic():
            # Citations can share a document; serialize creation and dispatch decisions.
            document = Document.objects.select_for_update().get(
                pk=self.document.pk
            )
            review_id = self.review_id
            if self.workflow_request is None:
                cancellation_generation_id = (
                    current_cancellation_generation_id()
                )
            else:
                review_id = self.workflow_request.citation.dataset.review_id
                cancellation_generation_id = (
                    self.workflow_request.cancellation_generation_id
                )
            text_result, queue_text = self.prepare_result(
                TextExtractionResult, document
            )
            figure_result, queue_figures = self.prepare_result(
                FigureExtractionResult, document
            )
            extractions = (
                (
                    text_result,
                    queue_text,
                    process_text_extraction_result,
                    Phase2TaskLink.Step.TEXT,
                ),
                (
                    figure_result,
                    queue_figures,
                    process_figure_extraction,
                    Phase2TaskLink.Step.FIGURES,
                ),
            )
            for result, should_queue, task, step in extractions:
                link = None
                if self.workflow_request is not None:
                    task_id = None
                    if not should_queue and result.workflow_request_id:
                        task_id = (
                            Phase2TaskLink.objects.filter(
                                workflow_request_id=result.workflow_request_id,
                                document=document,
                                step=step,
                            )
                            .values_list("task_id", flat=True)
                            .first()
                        )
                    link = Phase2TaskLink.objects.create(
                        workflow_request=self.workflow_request,
                        document=document,
                        step=step,
                        task_id=task_id,
                    )
                if should_queue:
                    transaction.on_commit(
                        partial(
                            self.enqueue,
                            task,
                            result,
                            review_id,
                            cancellation_generation_id,
                            link,
                        )
                    )
        return text_result, figure_result

    def prepare_result[
        ResultT: (TextExtractionResult, FigureExtractionResult)
    ](self, result_model: type[ResultT], document: Document) -> tuple[
        ResultT, bool
    ]:
        result, created = result_model.objects.get_or_create(
            document=document,
            defaults={"workflow_request": self.workflow_request},
        )
        if result.status == "canceled":
            result.status = "pending"
            result.workflow_request = self.workflow_request
            result.save(update_fields=["status", "workflow_request"])
            return result, True
        return result, created

    def enqueue(
        self,
        task: Task,
        result: TextExtractionResult | FigureExtractionResult,
        review_id: int | None,
        cancellation_generation_id: int,
        link=None,
    ) -> None:
        try:
            if self.task_priority:
                task = task.using(priority=self.task_priority)
            task_result = task.enqueue(
                document_id=result.document_id,
                review_id=review_id,
                cancellation_generation_id=cancellation_generation_id,
            )
        except Exception:
            type(result).objects.filter(pk=result.pk).update(status="failed")
            logger.exception(
                "Could not dispatch %s id=%s", type(result).__name__, result.pk
            )
        else:
            attach_task(link, task_result)
