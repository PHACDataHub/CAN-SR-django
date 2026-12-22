from django.conf import settings
from django.db import models
from django.db.models import Exists, F, OuterRef, Q, Value
from django.db.models.functions import Coalesce

from phac_aspc.django import fields

from proj.model_util import add_to_admin

from my_app.constants import DEFAULT_CONFIDENCE
from shortcuts import List, tdt

from .citation_dataset import CitationDataset, CitationDatasetColumn
from .citation_import import CitationSource
from .document import FigureExtractionStatus, TextExtractionStatus
from .screening_criteria import (
    L1ScreeningQuestion,
    L2ScreeningQuestion,
    Parameter,
    ScreeningActions,
)
from .screening_results import (
    L1ScreeningResult,
    L2ScreeningResult,
    ParameterExtractionResult,
    ScreeningResultStatus,
)


def _question_threshold_expression(overrides, fallback):
    if not overrides:
        return fallback
    return models.Case(
        *(
            models.When(question_id=question_id, then=Value(value))
            for question_id, value in overrides.items()
        ),
        default=fallback,
        output_field=models.FloatField(),
    )


class CitationAIStatus(models.TextChoices):
    NotScreenedYet = ("not_screened_yet", tdt("Not screened yet"))
    AutoExcluded = ("auto_excluded", tdt("Auto excluded"))
    ConfidentlyIncluded = (
        "confidently_included",
        tdt("Confidently included"),
    )
    AmbiguouslyIncluded = (
        "ambiguously_included",
        tdt("Ambiguously included"),
    )


class CitationHumanStatus(models.TextChoices):
    In = ("in", tdt("In"))
    Out = ("out", tdt("Out"))
    Unanswered = ("unanswered", tdt("Unanswered"))


class ValidationStage(models.TextChoices):
    L1 = "l1", tdt("L1 screening")
    L2 = "l2", tdt("L2 screening")


class AIValidation(models.TextChoices):
    Correct = "correct", tdt("Validated AI decision")
    Incorrect = "incorrect", tdt("Invalidated AI decision")


class ValidationDecision(models.TextChoices):
    In = "in", tdt("Screen in")
    Out = "out", tdt("Screen out")


class CitationStatus(models.TextChoices):
    In = ("in", tdt("In"))
    Out = ("out", tdt("Out"))
    Unanswered = ("unanswered", tdt("Unanswered"))
    Ambiguous = ("ambiguous", tdt("Ambiguous"))


CITATION_HAS_PDF = Q(document__file__isnull=False) & ~Q(document__file="")


class CitationQuerySet(models.QuerySet):
    def _annotate_progress(
        self, questions, result_model, *, screening, milestones=()
    ):
        questions = questions.filter(review_id=OuterRef("dataset__review_id"))
        results = result_model.objects.filter(
            citation_id=OuterRef(OuterRef("pk")),
            question_id=OuterRef("pk"),
            status=ScreeningResultStatus.COMPLETED,
        )
        finished_results = results
        if screening:
            finished_results = results.filter(
                critical_result__status=ScreeningResultStatus.COMPLETED
            )
        any_result = Exists(questions.filter(Exists(results)))
        unfinished = Exists(questions.filter(~Exists(finished_results)))
        return self.annotate(
            phase_progress=models.Case(
                models.When(
                    any_result & ~unfinished, then=Value(len(milestones) + 2)
                ),
                models.When(any_result, then=Value(len(milestones) + 1)),
                *milestones,
                default=Value(0),
            )
        )

    def add_l1_progress(self):
        return self._annotate_progress(
            L1ScreeningQuestion.active_objects.filter(disable_screening=False),
            L1ScreeningResult,
            screening=True,
        )

    def add_l2_progress(self):
        has_pdf = CITATION_HAS_PDF
        processed = has_pdf & Q(
            document__text_extraction_result__status=TextExtractionStatus.COMPLETED,
            document__figure_extraction_result__status=FigureExtractionStatus.COMPLETED,
        )
        return self._annotate_progress(
            L2ScreeningQuestion.active_objects.filter(disable_screening=False),
            L2ScreeningResult,
            screening=True,
            milestones=(
                models.When(processed, then=Value(2)),
                models.When(has_pdf, then=Value(1)),
            ),
        )

    def add_parameter_progress(self):
        return self._annotate_progress(
            Parameter.active_objects.all(),
            ParameterExtractionResult,
            screening=False,
        )

    def filter_parameter_processing(self, status):
        parameters = Parameter.active_objects.filter(
            review_id=OuterRef("dataset__review_id")
        )
        results = ParameterExtractionResult.objects.filter(
            citation_id=OuterRef(OuterRef("pk")),
            question_id=OuterRef("pk"),
        )
        has_result = Exists(parameters.filter(Exists(results)))
        if status == "unprocessed":
            return self.filter(~has_result)

        missing_result = Exists(parameters.filter(~Exists(results)))
        if status == "processed":
            return self.filter(has_result, ~missing_result)
        return self.filter(has_result, missing_result)

    def _validation_value(self, stage, field):
        return models.Subquery(
            CitationValidation.objects.filter(
                citation_id=OuterRef("pk"),
                stage=stage,
                decision__isnull=False,
            ).values(field)[:1]
        )

    def _annotate_stage_overall_status(self, stage, result_model):
        ai_field = f"{stage}_ai_status"
        queryset = getattr(self, f"add_{ai_field}")()
        active_results = result_model.objects.filter(
            citation_id=OuterRef("pk"),
            question__review_id=OuterRef("dataset__review_id"),
            question__deletion_time__isnull=True,
            question__disable_screening=False,
        )
        ai_status = models.Case(
            models.When(
                **{ai_field: CitationAIStatus.AutoExcluded},
                then=Value(CitationStatus.Out),
            ),
            models.When(
                **{ai_field: CitationAIStatus.ConfidentlyIncluded},
                then=Value(CitationStatus.In),
            ),
            models.When(
                Exists(active_results), then=Value(CitationStatus.Ambiguous)
            ),
            default=Value(CitationStatus.Unanswered),
        )
        return queryset.annotate(
            **{
                f"{stage}_overall_status": Coalesce(
                    self._validation_value(stage, "decision"),
                    ai_status,
                    output_field=models.CharField(),
                )
            }
        )

    def add_l1_overall_status(self):
        return self._annotate_stage_overall_status(
            ValidationStage.L1, L1ScreeningResult
        )

    def add_l2_overall_status(self):
        return self._annotate_stage_overall_status(
            ValidationStage.L2, L2ScreeningResult
        )

    def _annotate_stage_human_status(self, stage):
        return self.annotate(
            **{
                f"{stage}_human_status": Coalesce(
                    self._validation_value(stage, "decision"),
                    Value(CitationHumanStatus.Unanswered),
                    output_field=models.CharField(),
                )
            }
        )

    def add_l1_human_status(self):
        return self._annotate_stage_human_status(ValidationStage.L1)

    def add_l2_human_status(self):
        return self._annotate_stage_human_status(ValidationStage.L2)

    def add_l1_validation(self):
        return self.annotate(
            l1_validation=self._validation_value(
                ValidationStage.L1, "ai_decision"
            )
        )

    def add_l2_validation(self):
        return self.annotate(
            l2_validation=self._validation_value(
                ValidationStage.L2, "ai_decision"
            )
        )

    def _annotate_stage_ai_status(
        self,
        question_model,
        result_model,
        field_name,
        *,
        review_threshold=None,
        question_thresholds=None,
        critical_thresholds=None,
    ):
        active_questions = question_model.objects.filter(
            review_id=OuterRef("dataset__review_id"),
            deletion_time__isnull=True,
            disable_screening=False,
        )
        review_default = F("question__review__confidence")
        if review_threshold is not None:
            review_default = Value(review_threshold)
        # A question override of None uses the review threshold.
        question_default = _question_threshold_expression(
            question_thresholds, F("question__confidence")
        )
        threshold = Coalesce(
            question_default,
            review_default,
            Value(DEFAULT_CONFIDENCE),
            output_field=models.FloatField(),
        )
        critical_threshold = _question_threshold_expression(
            critical_thresholds, threshold
        )
        results = result_model.objects.filter(
            citation_id=OuterRef("pk"),
            question__review_id=F("citation__dataset__review_id"),
            question__deletion_time__isnull=True,
            question__disable_screening=False,
        ).alias(
            confidence_threshold=threshold,
            critical_confidence_threshold=critical_threshold,
        )
        confident_results = results.filter(
            status=ScreeningResultStatus.COMPLETED,
            confidence__gte=F("confidence_threshold"),
            selected_option__deletion_time__isnull=True,
            selected_option__question_id=F("question_id"),
            critical_result__status=ScreeningResultStatus.COMPLETED,
            critical_result__confidence__gte=F(
                "critical_confidence_threshold"
            ),
            critical_result__selected_option__isnull=True,
        )
        auto_excluded = confident_results.filter(
            selected_option__screening_action=ScreeningActions.ScreenOut
        )

        question_results = result_model.objects.filter(
            citation_id=OuterRef(OuterRef("pk")),
            question_id=OuterRef("pk"),
        )
        unfinished_questions = active_questions.filter(
            ~Exists(question_results)
        )
        pending_results = results.filter(
            status__in=[
                ScreeningResultStatus.PENDING,
                ScreeningResultStatus.NOT_STARTED,
            ]
        )
        confident_inclusions = question_results.filter(
            status=ScreeningResultStatus.COMPLETED,
            confidence__gte=threshold,
            selected_option__deletion_time__isnull=True,
            selected_option__question_id=F("question_id"),
            selected_option__screening_action=ScreeningActions.ScreenIn,
            critical_result__status=ScreeningResultStatus.COMPLETED,
            critical_result__confidence__gte=critical_threshold,
            critical_result__selected_option__isnull=True,
        )
        questions_without_confident_inclusion = active_questions.filter(
            ~Exists(confident_inclusions)
        )

        return self.annotate(
            **{
                field_name: models.Case(
                    models.When(
                        Exists(auto_excluded),
                        then=Value(CitationAIStatus.AutoExcluded),
                    ),
                    models.When(
                        ~Exists(active_questions),
                        then=Value(CitationAIStatus.NotScreenedYet),
                    ),
                    models.When(
                        Exists(unfinished_questions) | Exists(pending_results),
                        then=Value(CitationAIStatus.NotScreenedYet),
                    ),
                    models.When(
                        ~Exists(questions_without_confident_inclusion),
                        then=Value(CitationAIStatus.ConfidentlyIncluded),
                    ),
                    default=Value(CitationAIStatus.AmbiguouslyIncluded),
                    output_field=models.CharField(),
                )
            }
        )

    def add_l1_ai_status(
        self,
        *,
        review_threshold=None,
        question_thresholds=None,
        critical_thresholds=None,
    ):
        return self._annotate_stage_ai_status(
            L1ScreeningQuestion,
            L1ScreeningResult,
            "l1_ai_status",
            review_threshold=review_threshold,
            question_thresholds=question_thresholds,
            critical_thresholds=critical_thresholds,
        )

    def add_l2_ai_status(
        self,
        *,
        review_threshold=None,
        question_thresholds=None,
        critical_thresholds=None,
    ):
        return self._annotate_stage_ai_status(
            L2ScreeningQuestion,
            L2ScreeningResult,
            "l2_ai_status",
            review_threshold=review_threshold,
            question_thresholds=question_thresholds,
            critical_thresholds=critical_thresholds,
        )


class CitationManager(models.Manager.from_queryset(CitationQuerySet)):
    pass


@add_to_admin
class Citation(models.Model):
    objects = CitationManager()

    class Meta:
        ordering = ["order", "id"]

    dataset = fields.ForeignKey(
        CitationDataset,
        related_name="rows",
        on_delete=models.CASCADE,
        verbose_name=tdt("Dataset"),
    )
    title = fields.TextField(blank=True, default="", verbose_name=tdt("Title"))
    abstract = fields.TextField(
        blank=True, default="", verbose_name=tdt("Abstract")
    )
    doi = fields.TextField(blank=True, default="", verbose_name=tdt("DOI"))
    data = models.JSONField(default=dict, blank=True, verbose_name=tdt("Data"))
    order = fields.IntegerField(verbose_name=tdt("Insertion order"))

    source = fields.CharField(
        max_length=10, choices=CitationSource.choices, blank=True, default=""
    )
    request = fields.ForeignKey(
        "ImportRequest", on_delete=models.SET_NULL, null=True, blank=True
    )

    document = fields.ForeignKey(
        "my_app.Document",
        related_name="citations",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=tdt("Linked document"),
    )

    def __str__(self):
        return f"{self.dataset_id} row {self.order}"

    @property
    def display_title(self):
        title = self.title or tdt("Untitled citation")
        if self.pk is None:
            return title
        return f"#{self.pk} {title}"

    def serialize_for_prompt(self, columns: List[CitationDatasetColumn]):
        # could be used to flexibly include different columns in the prompt
        column_data = [
            (col.name, self.data.get(col.name, ""))
            for col in columns
            if col.name.strip().casefold() != "doi"
        ]
        included_data = [
            ("Title", self.title),
            ("Abstract", self.abstract),
            *column_data,
        ]

        return "\n".join([f"{pair[0]}: {pair[1]}" for pair in included_data])


@add_to_admin
class CitationValidation(models.Model):
    citation = fields.ForeignKey(
        Citation,
        on_delete=models.CASCADE,
        related_name="validations",
        verbose_name=tdt("Citation"),
    )
    user = fields.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        verbose_name=tdt("User"),
    )
    timestamp = models.DateTimeField(
        auto_now=True, verbose_name=tdt("Last edited")
    )
    stage = models.CharField(
        max_length=10,
        choices=ValidationStage.choices,
        verbose_name=tdt("Stage"),
    )
    ai_decision = models.CharField(
        max_length=9,
        choices=AIValidation.choices,
        null=True,
        blank=True,
        verbose_name=tdt("AI decision"),
    )
    decision = models.CharField(
        max_length=3,
        choices=ValidationDecision.choices,
        null=True,
        blank=True,
        verbose_name=tdt("Human screening decision"),
    )

    notes = models.TextField(blank=True, default="", verbose_name=tdt("Notes"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["citation", "stage"],
                name="unique_citation_validation_stage",
            )
        ]

    @property
    def ai_screened_in(self):
        return (self.decision == ValidationDecision.In) == (
            self.ai_decision == AIValidation.Correct
        )
