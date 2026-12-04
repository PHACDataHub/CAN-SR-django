from django.conf import settings
from django.db import models
from django.db.models import Q

from proj.model_util import add_to_admin
from proj.text import tdt


class CancellationGeneration(models.Model):
    """An ordinal boundary for canceling previously requested background work."""

    review = models.ForeignKey(
        "my_app.Review", null=True, blank=True, on_delete=models.CASCADE
    )
    created_at = models.DateTimeField(auto_now_add=True)


class WorkflowStatus(models.TextChoices):
    PENDING = "pending", tdt("Pending")
    COMPLETED = "completed", tdt("Completed")
    FAILED = "failed", tdt("Failed")
    CANCELED = "canceled", tdt("Canceled")


class WorkflowRequest(models.Model):
    cancellation_generation_id = models.PositiveBigIntegerField(default=0)
    status = models.CharField(
        max_length=20,
        choices=WorkflowStatus.choices,
        default=WorkflowStatus.PENDING,
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        abstract = True


@add_to_admin
class BulkWorkflowRequest(WorkflowRequest):
    class Phase(models.IntegerChoices):
        L1 = 1, tdt("Phase 1")
        L2 = 2, tdt("Phase 2")
        PARAMETERS = 3, tdt("Phase 3")

    phase = models.PositiveSmallIntegerField(
        choices=Phase.choices, default=Phase.L2
    )
    review = models.ForeignKey("my_app.Review", on_delete=models.CASCADE)
    citation = models.ForeignKey(
        # only for single-citation runs, null for multi-citation (bulk) runs
        "my_app.Citation",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["review", "phase"],
                condition=Q(
                    status=WorkflowStatus.PENDING, citation__isnull=True
                ),
                name="one_pending_bulk_workflow_per_phase",
            ),
            models.UniqueConstraint(
                fields=["citation", "phase"],
                condition=Q(
                    status=WorkflowStatus.PENDING, citation__isnull=False
                ),
                name="one_pending_single_workflow_per_phase",
            ),
        ]


@add_to_admin
class Phase2CitationWorkflowRequest(WorkflowRequest):
    class Process(models.TextChoices):
        NOT_STARTED = "not_started", tdt("Not started")
        DOWNLOAD_PDF = "download_pdf", tdt("PDF download")
        PROCESS_PDF = "process_pdf", tdt("PDF processing")
        L2 = "l2", tdt("L2 screening")

    citation = models.ForeignKey("my_app.Citation", on_delete=models.CASCADE)
    bulk_request = models.ForeignKey(
        BulkWorkflowRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="citation_requests",
    )
    should_download_pdf = models.BooleanField(default=True)
    should_process_pdf = models.BooleanField(default=True)
    should_run_l2 = models.BooleanField(default=True)
    overwrite_existing_l2 = models.BooleanField(default=True)
    current_process = models.CharField(
        max_length=20, choices=Process.choices, default=Process.NOT_STARTED
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["citation"],
                condition=Q(status=WorkflowStatus.PENDING),
                name="one_pending_workflow_per_citation",
            ),
        ]


class WorkflowTaskLink(models.Model):
    task = models.ForeignKey(
        "django_tasks_database.DBTaskResult",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )

    class Meta:
        abstract = True


class ScreeningStep(models.TextChoices):
    INITIAL = "initial", tdt("Initial screening")
    CRITICAL = "critical", tdt("Critical screening")


class Phase1TaskLink(WorkflowTaskLink):
    bulk_request = models.ForeignKey(
        BulkWorkflowRequest,
        on_delete=models.CASCADE,
        related_name="phase1_task_links",
    )
    citation = models.ForeignKey("my_app.Citation", on_delete=models.CASCADE)
    question = models.ForeignKey(
        "my_app.L1ScreeningQuestion", on_delete=models.CASCADE
    )
    step = models.CharField(max_length=20, choices=ScreeningStep.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bulk_request", "citation", "question", "step"],
                name="unique_phase1_workflow_step",
            )
        ]


class Phase2TaskLink(WorkflowTaskLink):
    class Step(models.TextChoices):
        DOWNLOAD = "download", tdt("PDF download")
        TEXT = "text", tdt("Text extraction")
        FIGURES = "figures", tdt("Figure extraction")
        INITIAL = ScreeningStep.INITIAL.value, ScreeningStep.INITIAL.label
        CRITICAL = ScreeningStep.CRITICAL.value, ScreeningStep.CRITICAL.label

    workflow_request = models.ForeignKey(
        Phase2CitationWorkflowRequest,
        on_delete=models.CASCADE,
        related_name="task_links",
    )
    question = models.ForeignKey(
        "my_app.L2ScreeningQuestion",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    document = models.ForeignKey(
        "my_app.Document", null=True, blank=True, on_delete=models.SET_NULL
    )
    step = models.CharField(max_length=20, choices=Step.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workflow_request", "step", "question"],
                condition=Q(question__isnull=False),
                name="unique_phase2_screening_step",
            ),
            models.UniqueConstraint(
                fields=["workflow_request", "step"],
                condition=Q(question__isnull=True),
                name="unique_phase2_pdf_step",
            ),
        ]


class Phase3TaskLink(WorkflowTaskLink):
    bulk_request = models.ForeignKey(
        BulkWorkflowRequest,
        on_delete=models.CASCADE,
        related_name="phase3_task_links",
    )
    citation = models.ForeignKey("my_app.Citation", on_delete=models.CASCADE)
    parameter = models.ForeignKey("my_app.Parameter", on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["bulk_request", "citation", "parameter"],
                name="unique_phase3_workflow_step",
            )
        ]
