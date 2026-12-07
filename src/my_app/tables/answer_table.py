from types import SimpleNamespace
from typing import Literal

from django.db.models import (
    DateTimeField,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Subquery,
    Value,
)

from proj.text import tdt

from my_app.models import Citation, ScreeningResultStatus

from .common import (
    AnnotateCitationStatuses,
    CitationIDColumn,
    DetailColumn,
    QuestionColumn,
    ReviewTableDef,
    StatusColumns,
)
from .table_framework import (
    AbbreviatedAttributeColumn,
    AttributeColumn,
    ChoiceAttributeColumn,
    NumericAttributeColumn,
)


class AnswerTableDef(ReviewTableDef):
    stage: Literal["l1", "l2"] = None
    result_model = None
    answer_model = None
    default_ordering = ("citation_id", "question_id")

    def get_columns(self):
        return [
            AttributeColumn(
                "id",
                tdt("AI answer ID"),
                attribute="pk",
                sort_field="answer_id",
            ),
            CitationIDColumn(
                "citation_id", tdt("Citation ID"), sort_field="citation_id"
            ),
            AbbreviatedAttributeColumn(
                "title",
                tdt("Title"),
                attribute="citation.title",
                sort_field="citation__title",
            ),
            AbbreviatedAttributeColumn(
                "abstract",
                tdt("Abstract"),
                attribute="citation.abstract",
                default_enabled=False,
            ),
            QuestionColumn(stage=self.stage),
            *self.answer_columns(),
            *StatusColumns(stage=self.stage, attribute_prefix=""),
            DetailColumn(stage=self.stage),
        ]

    def answer_columns(self):
        raise NotImplementedError

    def ai_columns(self, prefix=""):
        return [
            ChoiceAttributeColumn(
                "job_status",
                tdt("AI job status"),
                attribute=f"{prefix}status",
                choices=ScreeningResultStatus,
            ),
            AttributeColumn(
                "ai_answer",
                tdt("AI answer"),
                attribute=f"{prefix}selected_option.option_text",
            ),
            NumericAttributeColumn(
                "ai_confidence",
                tdt("AI confidence"),
                attribute=f"{prefix}confidence",
            ),
            AbbreviatedAttributeColumn(
                "ai_explanation",
                tdt("AI explanation"),
                attribute=f"{prefix}explanation",
            ),
            ChoiceAttributeColumn(
                "critical_status",
                tdt("Critical-agent job status"),
                attribute=f"{prefix}critical_result.status",
                choices=ScreeningResultStatus,
            ),
            AttributeColumn(
                "critical_answer",
                tdt("Critical-agent answer"),
                attribute=f"{prefix}critical_result.selected_option.option_text",
            ),
            NumericAttributeColumn(
                "critical_confidence",
                tdt("Critical-agent confidence"),
                attribute=f"{prefix}critical_result.confidence",
            ),
            AttributeColumn(
                "critical_error",
                tdt("Critical-agent error"),
                attribute=f"{prefix}critical_result.error",
                default_enabled=False,
            ),
        ]

    def human_columns(self, prefix=""):
        return [
            AttributeColumn(
                "human_answer",
                tdt("Human answer"),
                attribute=f"{prefix}selected_option.option_text",
            ),
            AttributeColumn(
                "human_user", tdt("Answered by"), attribute=f"{prefix}user"
            ),
            AbbreviatedAttributeColumn(
                "human_notes", tdt("Human notes"), attribute=f"{prefix}notes"
            ),
        ]

    def get_base_queryset(self):
        return self.scoped_answers(self.result_model)

    def scoped_answers(self, model):
        return model.objects.filter(
            citation__dataset__review=self.review,
            question__review=self.review,
        )

    def get_queryset(self):
        results = self.get_base_queryset()
        answers = self.scoped_answers(self.answer_model)
        pair = {
            "citation_id": OuterRef("citation_id"),
            "question_id": OuterRef("question_id"),
        }
        ai_rows = results.annotate(
            answer_id=F("pk"),
            ai_updated_at=F("updated_at"),
            human_updated_at=Subquery(
                answers.filter(**pair).values("updated_at")
            ),
        )
        human_only_rows = answers.filter(
            ~Exists(results.filter(**pair))
        ).annotate(
            answer_id=Value(None, output_field=IntegerField()),
            ai_updated_at=Value(None, output_field=DateTimeField()),
            human_updated_at=F("updated_at"),
        )
        fields = (
            "citation_id",
            "question_id",
            "citation__title",
            "citation__abstract",
            "question__question_text",
            "answer_id",
            "ai_updated_at",
            "human_updated_at",
            *self.status_fields,
        )
        ai_rows = self.filter_queryset(self.annotate_queryset(ai_rows))
        human_only_rows = self.filter_queryset(
            self.annotate_queryset(human_only_rows)
        )
        return self.order_queryset(
            ai_rows.values(*fields).union(
                human_only_rows.values(*fields), all=True
            )
        )

    @property
    def status_fields(self):
        return [
            column.key
            for column in self.enabled_columns
            if column.key.endswith("_status")
            and column.key.startswith(("l1_", "l2_"))
        ]

    def annotate_queryset(self, queryset):
        citations = AnnotateCitationStatuses(
            Citation.objects.filter(pk=OuterRef("citation_id")),
            self.status_fields,
        )
        return queryset.annotate(
            **{
                key: Subquery(citations.values(key)[:1])
                for key in self.status_fields
            }
        )

    def prepare_page(self, records):
        if not records:
            return
        citation_ids = {record["citation_id"] for record in records}
        question_ids = {record["question_id"] for record in records}
        results = {
            (result.citation_id, result.question_id): result
            for result in self.result_model.objects.filter(
                citation_id__in=citation_ids,
                question_id__in=question_ids,
            ).select_related(
                "selected_option", "critical_result__selected_option"
            )
        }
        answers = {
            (answer.citation_id, answer.question_id): answer
            for answer in self.answer_model.objects.filter(
                citation_id__in=citation_ids,
                question_id__in=question_ids,
            ).select_related("selected_option", "user")
        }
        records[:] = [
            SimpleNamespace(
                **record,
                pk=record["answer_id"],
                citation=SimpleNamespace(
                    title=record["citation__title"],
                    abstract=record["citation__abstract"],
                ),
                question=SimpleNamespace(
                    question_text=record["question__question_text"]
                ),
                table_ai=results.get(
                    (record["citation_id"], record["question_id"])
                ),
                table_human=answers.get(
                    (record["citation_id"], record["question_id"])
                ),
            )
            for record in records
        ]
