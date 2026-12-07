from django.conf import settings
from django.db import models

from phac_aspc.django import fields

from proj.model_util import add_to_admin
from proj.text import tdt

from .review import Review
from .screening_criteria import L1ScreeningQuestion, L2ScreeningQuestion


class ScreeningResultStatus(models.TextChoices):
    # Screening is considered not-started if a result doesn't exist
    # i.e. not_started will never be in the DB
    # but this type is re-used elsewhere
    NOT_STARTED = ("not_started", tdt("Not Started"))
    PENDING = ("pending", tdt("Pending"))
    COMPLETED = ("completed", tdt("Completed"))
    ABANDONED = ("abandoned", tdt("Abandoned"))


class ParameterAnswerAgreement(models.TextChoices):
    DETECTION_DISAGREEMENT = (
        "detection_disagreement",
        tdt("Detection disagreement"),
    )
    ABSENCE_AGREEMENT = ("absence_agreement", tdt("Agreed absent"))
    VALUE_AGREEMENT = ("value_agreement", tdt("Correct"))
    VALUE_DISAGREEMENT = (
        "value_disagreement",
        tdt("Potential value disagreement"),
    )


class CitationQueryResult(models.Model):
    class Meta:
        abstract = True

    citation = models.ForeignKey("Citation", on_delete=models.CASCADE)
    language_model = models.ForeignKey(
        "LanguageModel",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    # question =  models.ForeignKey(... override)
    # selected_option = models.ForeignKey(... override)

    status = models.CharField(
        max_length=20,
        choices=ScreeningResultStatus.choices,
        default=ScreeningResultStatus.PENDING,
        null=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    abandoned_at = models.DateTimeField(null=True, blank=True)

    confidence = models.FloatField(null=True, blank=True)
    explanation = models.TextField(null=True, blank=True)


class HumanAnswer(models.Model):
    class Meta:
        abstract = True
        unique_together = ("citation", "question")

    citation = models.ForeignKey("Citation", on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
        verbose_name=tdt("User"),
    )
    notes = models.TextField(
        null=True,
        blank=True,
        verbose_name=tdt("Notes"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class L1ScreeningResult(CitationQueryResult):
    bulk_request = models.ForeignKey(
        "my_app.BulkWorkflowRequest",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="l1_results",
    )
    question = models.ForeignKey(
        "L1ScreeningQuestion", on_delete=models.CASCADE
    )
    selected_option = models.ForeignKey(
        "L1ScreeningQuestionOption",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    class Meta:
        unique_together = ("citation", "question")


class L2ScreeningResult(CitationQueryResult):
    workflow_request = models.ForeignKey(
        "my_app.Phase2CitationWorkflowRequest",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="screening_results",
    )
    question = models.ForeignKey(
        "L2ScreeningQuestion", on_delete=models.CASCADE
    )
    selected_option = models.ForeignKey(
        "L2ScreeningQuestionOption",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    evidence_sentences = models.JSONField(
        default=list,
        blank=True,
    )
    evidence_tables = models.JSONField(
        default=list,
        blank=True,
    )
    evidence_figures = models.JSONField(
        default=list,
        blank=True,
    )

    class Meta:
        unique_together = ("citation", "question")


class L1HumanAnswer(HumanAnswer):
    question = models.ForeignKey(
        "L1ScreeningQuestion", on_delete=models.CASCADE
    )
    selected_option = models.ForeignKey(
        "L1ScreeningQuestionOption",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )


class L2HumanAnswer(HumanAnswer):
    question = models.ForeignKey(
        "L2ScreeningQuestion", on_delete=models.CASCADE
    )
    selected_option = models.ForeignKey(
        "L2ScreeningQuestionOption",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )


class ParameterHumanAnswer(HumanAnswer):
    question = models.ForeignKey("Parameter", on_delete=models.CASCADE)
    found = models.BooleanField(default=False)
    value = models.TextField(null=True, blank=True)
    selected_option = models.ForeignKey(
        "ParameterOption",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )


class ParameterExtractionResult(CitationQueryResult):
    bulk_request = models.ForeignKey(
        "my_app.BulkWorkflowRequest",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="parameter_results",
    )
    question = models.ForeignKey("Parameter", on_delete=models.CASCADE)
    found = models.BooleanField(default=False)
    value = models.TextField(null=True, blank=True)
    selected_option = models.ForeignKey(
        "ParameterOption",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    explanation = models.TextField(null=True, blank=True)
    evidence_sentences = models.JSONField(
        default=list,
        blank=True,
    )
    evidence_tables = models.JSONField(
        default=list,
        blank=True,
    )
    evidence_figures = models.JSONField(
        default=list,
        blank=True,
    )

    class Meta:
        unique_together = ("citation", "question")


class CriticalScreeningResult(models.Model):
    """A completed result with no selected option agrees with the first model."""

    class Meta:
        abstract = True

    language_model = models.ForeignKey(
        "LanguageModel", on_delete=models.SET_NULL, null=True, blank=True
    )
    status = models.CharField(
        max_length=20,
        choices=ScreeningResultStatus.choices,
        default=ScreeningResultStatus.PENDING,
    )
    confidence = models.FloatField(null=True, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    abandoned_at = models.DateTimeField(null=True, blank=True)


class L1CriticalScreeningResult(CriticalScreeningResult):
    initial_result = models.OneToOneField(
        "L1ScreeningResult",
        on_delete=models.CASCADE,
        related_name="critical_result",
    )
    selected_option = models.ForeignKey(
        "L1ScreeningQuestionOption",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )


class L2CriticalScreeningResult(CriticalScreeningResult):
    initial_result = models.OneToOneField(
        "L2ScreeningResult",
        on_delete=models.CASCADE,
        related_name="critical_result",
    )
    selected_option = models.ForeignKey(
        "L2ScreeningQuestionOption",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
