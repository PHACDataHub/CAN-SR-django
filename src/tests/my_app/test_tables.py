from django.db import connection
from django.http import QueryDict
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from freezegun import freeze_time
from phac_aspc.rules import patch_rules

from my_app.model_factories import (
    CitationDatasetColumnFactory,
    CitationFactory,
    CitationValidationFactory,
    L1HumanAnswerFactory,
    L1ScreeningResultFactory,
    L2HumanAnswerFactory,
    L2ScreeningResultFactory,
    ReviewFactory,
)
from my_app.models import (
    Citation,
    CitationHumanStatus,
    L1CriticalScreeningResult,
    ScreeningActions,
    ScreeningResultStatus,
)
from my_app.tables.ai_answer_table import L1AIAnswerTableDef
from my_app.tables.citation_table import CitationTableDef
from my_app.tables.table_framework import AttributeColumn, TableDef, TableView

COL_SELECTION_FORM_PREFIX = TableDef.COL_SELECTION_FORM_PREFIX

TABLE_ROUTES = [
    "citation_table",
    "l1_ai_answer_table",
    "l2_ai_answer_table",
]


def selection(*columns, **params):
    data = QueryDict(mutable=True)
    data[f"{COL_SELECTION_FORM_PREFIX}-submitted"] = "True"
    data.setlist(f"{COL_SELECTION_FORM_PREFIX}-columns", columns)
    data.update(params)
    return data


@pytest.mark.parametrize("route", TABLE_ROUTES)
def test_table_access_and_navigation(vanilla_client, route):
    review = ReviewFactory()
    url = reverse(route, args=[review.pk])
    with patch_rules(can_access_review=False):
        assert vanilla_client.get(url).status_code == 403
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url)
    assert response.status_code == 200
    for name in TABLE_ROUTES:
        assert reverse(name, args=[review.pk]) in response.content.decode()


def test_review_links_to_tables(vanilla_client):
    review = ReviewFactory()
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            reverse("review_detail", args=[review.pk])
        )
    for name in TABLE_ROUTES:
        assert reverse(name, args=[review.pk]) in response.content.decode()


def test_citation_defaults_and_dataset_selection(vanilla_client):
    citation = CitationFactory(data={"Journal": "Journal example"})
    dataset_column = CitationDatasetColumnFactory(
        dataset=citation.dataset, name="Journal"
    )
    table = CitationTableDef(review=citation.dataset.review)
    key = f"dataset_{dataset_column.pk}"
    assert key not in {column.key for column in table.enabled_columns}
    assert len(table.filter_forms) == 6
    assert "view" not in {column.key for column in table.export_columns}
    url = reverse("citation_table", args=[citation.dataset.review_id])
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url, selection(key))
        empty = vanilla_client.get(url, selection())
    assert [column.key for column in response.context["columns"]] == [
        key,
        "view",
    ]
    assert "Journal example" in response.content.decode()
    assert not response.context["filter_forms"]
    assert [column.key for column in empty.context["columns"]] == ["view"]


def test_citation_filter_only_applies_to_enabled_columns(vanilla_client):
    first = CitationFactory()
    other = CitationFactory(dataset=first.dataset)
    CitationValidationFactory(citation=first)
    params = {"filter_form_l1_human_status-status": CitationHumanStatus.In}
    url = reverse("citation_table", args=[first.dataset.review_id])
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            url, selection("title", "l1_human_status", **params)
        )
        disabled = vanilla_client.get(url, selection("title", **params))
    assert [row.pk for row in response.context["page_obj"]] == [first.pk]
    assert {row.pk for row in disabled.context["page_obj"]} == {
        first.pk,
        other.pk,
    }
    assert (
        'name="filter_form_l1_human_status-status"'
        not in disabled.content.decode()
    )


def test_citation_validation_columns_filter_by_agreement(vanilla_client):
    first = CitationValidationFactory(
        stage="l2", ai_decision="incorrect"
    ).citation
    other = CitationFactory(dataset=first.dataset)
    CitationValidationFactory(citation=other, stage="l2")
    url = reverse("citation_table", args=[first.dataset.review_id])
    params = {"filter_form_l2_validation-status": "incorrect"}
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            url, selection("l2_validation", **params)
        )
    assert list(response.context["page_obj"]) == [first]
    assert b"Invalidated AI decision" in response.content


def test_sort_and_invalid_inputs(vanilla_client):
    first = CitationFactory(title="A")
    last = CitationFactory(dataset=first.dataset, title="Z")
    url = reverse("citation_table", args=[first.dataset.review_id])
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            url,
            selection(
                "title",
                **{"sort_form-column": "title", "sort_form-direction": "desc"},
            ),
        )
        invalid = vanilla_client.get(
            url, selection("title", **{"sort_form-column": "arbitrary_sql"})
        )
    assert [row.pk for row in response.context["page_obj"]] == [
        last.pk,
        first.pk,
    ]
    assert invalid.status_code == 200
    assert invalid.context["sort_form"].errors


def test_pagination_preserves_multiple_selections(vanilla_client):
    citation = CitationFactory()
    CitationFactory.create_batch(25, dataset=citation.dataset)
    CitationFactory()
    url = reverse("citation_table", args=[citation.dataset.review_id])
    params = selection(
        "title",
        "l1_ai_status",
        **{"sort_form-column": "title", "sort_form-direction": "asc"},
    )
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url, params)
        params["page"] = 2
        second = vanilla_client.get(url, params)
    assert len(response.context["page_obj"]) == 25
    assert len(second.context["page_obj"]) == 1
    content = response.content.decode()
    assert (
        f"{COL_SELECTION_FORM_PREFIX}-columns=title&amp;{COL_SELECTION_FORM_PREFIX}-columns=l1_ai_status"
        in content
    )
    assert "sort_form-column=title" in content


@pytest.mark.parametrize(
    "route,factory",
    [
        ("l1_ai_answer_table", L1ScreeningResultFactory),
        ("l2_ai_answer_table", L2ScreeningResultFactory),
    ],
)
def test_answer_tables_are_review_scoped(vanilla_client, route, factory):
    record = factory()
    foreign = factory()
    factory(citation=record.citation, question=foreign.question)
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            reverse(route, args=[record.citation.dataset.review_id])
        )
    assert response.status_code == 200
    assert [row.pk for row in response.context["page_obj"]] == [record.pk]
    table = response.context["table_def"]
    assert not any(
        column.key.startswith("dataset_") for column in table.columns
    )
    question_column = next(
        column for column in table.columns if column.key == "question"
    )
    assert question_column.render_cell(record) == record.question.question_text


def test_joined_ai_and_human_answer_fields(vanilla_client):
    result = L1ScreeningResultFactory(explanation="AI explanation here")
    L1CriticalScreeningResult.objects.create(
        initial_result=result,
        status=ScreeningResultStatus.COMPLETED,
        confidence=0.93,
    )
    L1HumanAnswerFactory(
        citation=result.citation,
        question=result.question,
        notes="Human review notes",
    )
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            reverse(
                "l1_ai_answer_table", args=[result.citation.dataset.review_id]
            )
        )
    content = response.content.decode()
    assert "Human review notes" in content
    assert "AI explanation here" in content
    assert "0.93" in content
    assert (
        reverse(
            "l1_answer_detail_modal",
            args=[result.citation_id, result.question_id],
        )
        in content
    )


@pytest.mark.parametrize(
    "stage,result_factory,answer_factory",
    [
        ("l1", L1ScreeningResultFactory, L1HumanAnswerFactory),
        ("l2", L2ScreeningResultFactory, L2HumanAnswerFactory),
    ],
)
def test_answer_table_keeps_human_only_rows_and_timestamps(
    vanilla_client, stage, result_factory, answer_factory
):
    first = CitationFactory(title="A")
    second = CitationFactory(dataset=first.dataset, title="Z")
    with freeze_time("2026-01-01"):
        result = result_factory(citation=first)
    with freeze_time("2026-01-02"):
        matched = answer_factory(citation=first, question=result.question)
    with freeze_time("2026-01-03"):
        answer = answer_factory(
            citation=second,
            question=result.question,
            notes="Human-only review notes",
        )
    answer_factory(citation=first)
    url = reverse(f"{stage}_ai_answer_table", args=[first.dataset.review_id])
    params = {
        "sort_form-column": "human_updated_at",
        "sort_form-direction": "desc",
        "filter_form_question-question": result.question_id,
    }
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url, params)
        by_title = vanilla_client.get(
            url,
            {
                **params,
                "sort_form-column": "title",
                "sort_form-direction": "asc",
            },
        )
        removed = vanilla_client.get(
            f"/reviews/{first.dataset.review_id}/tables/{stage}-human-answers/"
        )

    assert response.status_code == 200
    assert removed.status_code == 404
    rows = list(response.context["page_obj"])
    assert [row.citation_id for row in rows] == [second.pk, first.pk]
    assert [row.human_updated_at for row in rows] == [
        answer.updated_at,
        matched.updated_at,
    ]
    assert [row.ai_updated_at for row in rows] == [None, result.updated_at]
    assert b"Human-only review notes" in response.content
    with patch_rules(can_access_review=True):
        exported = vanilla_client.get(
            reverse(
                f"{stage}_ai_answer_table_excel",
                args=[first.dataset.review_id],
            ),
            params,
        )
    headers, *data = excel_rows(exported)
    assert [row[headers.index("Title")] for row in data] == ["Z", "A"]
    assert data[0][headers.index("Human notes")] == "Human-only review notes"
    assert (
        data[0][headers.index("Human answer last updated")]
        == "2026-01-03 00:00:00"
    )
    assert [row.citation_id for row in by_title.context["page_obj"]] == [
        first.pk,
        second.pk,
    ]


def test_answer_loading_is_batched():
    result = L1ScreeningResultFactory()
    table = L1AIAnswerTableDef(review=result.citation.dataset.review)
    with CaptureQueriesContext(connection) as single_queries:
        records = list(table.get_queryset())
        table.prepare_page(records)
        for record in records:
            for column in table.enabled_columns:
                column.render_cell(record)
    L1ScreeningResultFactory.create_batch(20, citation=result.citation)
    with CaptureQueriesContext(connection) as many_queries:
        records = list(table.get_queryset())
        table.prepare_page(records)
        for record in records:
            for column in table.enabled_columns:
                column.render_cell(record)
    assert len(many_queries) == len(single_queries)


def test_citation_last_updated_handles_missing_related_records():
    citation = CitationFactory()
    with freeze_time("2026-01-01"):
        result = L1ScreeningResultFactory(citation=citation)
    with freeze_time("2026-01-03"):
        critical = L1CriticalScreeningResult.objects.create(
            initial_result=result
        )
    empty = CitationFactory(dataset=citation.dataset)
    table = CitationTableDef(
        review=citation.dataset.review, data=selection("last_updated")
    )
    rows = {row.pk: row for row in table.get_queryset()}
    assert rows[citation.pk].last_updated == critical.updated_at
    assert rows[empty.pk].last_updated is None


@pytest.mark.parametrize(
    "route,factory",
    [
        ("citation_detail_modal", None),
        ("l1_answer_detail_modal", L1ScreeningResultFactory),
        ("l2_answer_detail_modal", L2ScreeningResultFactory),
    ],
)
def test_detail_modals_access_and_cross_review(vanilla_client, route, factory):
    citation = CitationFactory()
    args = [citation.pk]
    if factory:
        result = factory(citation=citation)
        args.append(result.question_id)
    url = reverse(route, args=args)
    with patch_rules(can_access_review=False):
        assert vanilla_client.get(url).status_code == 403
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(url)
        assert response.status_code == 200
        assert b"data-modal" in response.content
        if factory:
            foreign = factory()
            assert (
                vanilla_client.get(
                    reverse(route, args=[citation.pk, foreign.question_id])
                ).status_code
                == 404
            )


def test_framework_can_paginate_union_queryset():
    first = CitationFactory()
    second = CitationFactory(dataset=first.dataset)

    class UnionTable(TableDef):
        columns = [AttributeColumn("title", "Title", sort_field="title")]

        def get_base_queryset(self):
            return (
                Citation.objects.filter(pk=first.pk)
                .order_by()
                .union(Citation.objects.filter(pk=second.pk).order_by())
            )

    class UnionView(TableView):
        table_def_class = UnionTable
        paginate_by = 1

    view = UnionView()
    view.setup(RequestFactory().get("/", {"sort_form-column": "title"}))
    queryset = view.get_queryset()
    paginator, page, records, is_paginated = view.paginate_queryset(
        queryset, 1
    )
    assert paginator.count == 2
    assert len(records) == 1
    assert is_paginated


@pytest.mark.parametrize("length", [0, 100, 101, 250])
def test_abbreviated_columns_preserve_full_export_text(length):
    from types import SimpleNamespace

    from my_app.tables.table_framework import AbbreviatedAttributeColumn

    text = ("A" * 50 + "middle" * 30 + "Z" * 50)[:length]
    column = AbbreviatedAttributeColumn(
        "text", "Text", null_fallback="Missing"
    )
    record = SimpleNamespace(text=text)
    expected = text
    if length > 100:
        expected = text[:50] + "…" + text[-50:]
    assert column.render_cell(record) == expected
    assert column.render_plaintext_cell(record) == text
    assert column.render_cell(SimpleNamespace(text=None)) == "Missing"


def test_choice_and_datetime_attribute_columns():
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from my_app.tables.table_framework import (
        AttributeColumn,
        ChoiceAttributeColumn,
        DateTimeAttributeColumn,
    )

    record = SimpleNamespace(
        status=CitationHumanStatus.Unanswered,
        timestamp=datetime(
            2026, 10, 8, 13, 14, 15, 123456, tzinfo=timezone.utc
        ),
    )
    assert (
        AttributeColumn("status", "Status").render_cell(record) == "unanswered"
    )
    choice = ChoiceAttributeColumn(
        "status", "Status", choices=CitationHumanStatus
    )
    assert choice.render_cell(record) == CitationHumanStatus.Unanswered.label
    timestamp = DateTimeAttributeColumn("timestamp", "Timestamp")
    assert timestamp.render_cell(record) == "2026-10-08 13:14:15"
    assert timestamp.render_cell(SimpleNamespace(timestamp=None)) == ""


def test_status_filters_have_distinct_labels():
    table = CitationTableDef(review=ReviewFactory())
    labels = [
        form.fields["status"].label for form in table.filter_forms.values()
    ]
    assert len(set(labels)) == 6
    assert labels == [
        column.render_plaintext_header()
        for column in table.enabled_columns
        if column.key in table.filter_forms
    ]


def test_citation_excel_export_uses_applied_table_state(vanilla_client):
    citations = [
        CitationFactory(title="=1+1", abstract="Full abstract " * 20),
    ]
    citations.extend(
        CitationFactory(
            dataset=citations[0].dataset,
            title=f"Citation {index:02}",
        )
        for index in range(25)
    )
    for citation in citations:
        CitationValidationFactory(citation=citation)
    CitationFactory(dataset=citations[0].dataset, title="Filtered out")
    CitationValidationFactory()
    args = [citations[0].dataset.review_id]
    export_url = reverse("citation_table_excel", args=args)
    params = selection(
        "title",
        "abstract",
        "l1_human_status",
        page=2,
        **{
            "filter_form_l1_human_status-status": CitationHumanStatus.In,
            "sort_form-column": "title",
            "sort_form-direction": "desc",
        },
    )
    with patch_rules(can_access_review=False):
        assert vanilla_client.get(export_url, params).status_code == 403
    with patch_rules(can_access_review=True):
        page = vanilla_client.get(reverse("citation_table", args=args), params)
        response = vanilla_client.get(export_url, params)

    params.pop("page")
    href = f'{export_url}?{params.urlencode().replace("&", "&amp;")}'
    assert href in page.content.decode()
    rows = excel_rows(response)
    assert rows[0] == ("Title", "Abstract", "L1 human validation")
    assert [row[0] for row in rows[1:]] == [
        citation.title for citation in reversed(citations)
    ]
    assert rows[-1][1] == citations[0].abstract


def excel_rows(response):
    from io import BytesIO

    from openpyxl import load_workbook

    assert response.status_code == 200
    assert response["Content-Disposition"].startswith("attachment; filename=")
    workbook = load_workbook(
        BytesIO(response.content), read_only=True, data_only=True
    )
    try:
        return list(workbook.active.values)
    finally:
        workbook.close()


def test_dataset_excel_exports_plaintext_titles(vanilla_client):
    citation = CitationFactory(title="Research & evidence")
    with patch_rules(can_access_review=True):
        response = vanilla_client.get(
            reverse(
                "citation_dataset_excel", args=[citation.dataset.review_id]
            ),
            selection("title"),
        )

    assert excel_rows(response) == [("Title",), (citation.title,)]
