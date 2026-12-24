import base64
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from phac_aspc.rules import patch_rules

from my_app.models import (
    Citation,
    CitationDataset,
    CitationDatasetColumn,
    ImportRequest,
    Review,
    ReviewUserLink,
)
from my_app.services.upload_citation_dataset_service import (
    CitationDatasetImporter,
    CsvCitationDatasetImportSource,
    RisCitationDatasetImportSource,
    import_citation_dataset,
)
from my_app.tasks.file_citation_import import review_file_import

pytestmark = pytest.mark.view


class StubCitationDatasetImportSource:
    def __init__(self, column_names, row_values):
        self._column_names = column_names
        self._row_values = row_values

    def get_column_names(self):
        return self._column_names

    def iter_row_values(self):
        return iter(self._row_values)


def test_csv_source_parses_headers_and_rows():
    source = CsvCitationDatasetImportSource.from_input(
        b"title,year\nFirst citation,2020\nSecond citation,2021\n"
    )

    assert source.get_column_names() == ["title", "year"]
    assert list(source.iter_row_values()) == [
        ("First citation", "2020"),
        ("Second citation", "2021"),
    ]


def test_ris_source_collects_fields_across_citations():
    source = RisCitationDatasetImportSource.from_input(
        b"TY  - JOUR\nTI  - First citation\nAB  - First abstract\n"
        b"AU  - Doe, Jane\nAU  - Smith, John\nPY  - 2020\nER  - \n"
        b"TY  - JOUR\nT1  - Second citation\nN2  - Second abstract\n"
        b"KW  - public health\nER  - \n"
    )

    columns = source.get_column_names()
    assert {"title", "abstract", "authors", "year", "keywords"} <= set(columns)
    rows = [dict(zip(columns, values)) for values in source.iter_row_values()]
    assert rows[0]["title"] == "First citation"
    assert rows[0]["authors"] == "Doe, Jane; Smith, John"
    assert rows[1]["title"] == "Second citation"
    assert rows[1]["abstract"] == "Second abstract"
    assert rows[1]["year"] == ""
    assert rows[1]["keywords"] == "public health"


def test_ris_source_rejects_files_without_citations():
    with pytest.raises(ValueError, match="no citations"):
        RisCitationDatasetImportSource.from_input("not a RIS file")


def test_build_citation_dataset_from_source_creates_expected_records():
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )
    source = StubCitationDatasetImportSource(
        [" TITLE ", "year", " abstract "],
        [
            ("First citation", "2020", "First abstract"),
            ("Second citation", "2021", "Second abstract"),
        ],
    )

    result = CitationDatasetImporter(review, source).run()

    assert result.row_count == 2
    assert result.column_count == 1
    assert result.dataset.review == review

    dataset = result.dataset
    assert [column.name for column in dataset.columns.order_by("id")] == [
        "year"
    ]
    assert [row.order for row in dataset.rows.order_by("order")] == [1, 2]
    assert dataset.rows.get(order=1).title == "First citation"
    assert dataset.rows.get(order=1).abstract == "First abstract"
    assert dataset.rows.get(order=1).data == {"year": "2020"}
    assert dataset.rows.get(order=2).title == "Second citation"
    assert dataset.rows.get(order=2).abstract == "Second abstract"
    assert dataset.rows.get(order=2).data == {"year": "2021"}


def test_build_citation_dataset_from_source_rolls_back_on_row_length_mismatch():
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )

    source = StubCitationDatasetImportSource(
        ["title", "year"],
        [("First citation", "2020"), ("Broken row",)],
    )

    with pytest.raises(ValueError, match="same number of values"):
        CitationDatasetImporter(review, source).run()

    assert CitationDataset.objects.filter(review=review).count() == 0


@pytest.mark.parametrize(
    "content,format",
    [
        (
            "title,abstract, DOI ,year\nFirst,Summary,10.1234/example,2020\n"
            "Second,Summary,,2021\n",
            "csv",
        ),
        (
            "TY  - JOUR\nTI  - First\nAB  - Summary\n"
            "DO  - 10.1234/example\nPY  - 2020\nER  - \n"
            "TY  - JOUR\nTI  - Second\nAB  - Summary\n"
            "PY  - 2021\nER  - \n",
            "ris",
        ),
    ],
)
def test_import_stores_optional_doi_as_static_field(content, format):
    from my_app.model_factories import ReviewFactory

    result = import_citation_dataset(ReviewFactory(), content, format=format)
    first, second = result.dataset.rows.all()

    assert first.doi == "10.1234/example"
    assert second.doi == ""
    assert "doi" not in first.data
    assert result.dataset.columns.filter(name="year").exists()
    assert not result.dataset.columns.filter(name__iexact="doi").exists()
    assert result.column_count == result.dataset.columns.count()


def test_import_rejects_duplicate_doi_mappings():
    from my_app.model_factories import ReviewFactory

    with pytest.raises(ValueError, match="same dataset column"):
        import_citation_dataset(
            ReviewFactory(),
            "identifier,other\nfirst,second\n",
            mappings=["doi", "DOI"],
        )


example_csv = """title,year,abstract,month,day
First citation,2020,An abstract,January,1
Second citation,2021,Another abstract,February,2
Third citation,2022,Yet another abstract,March,3
Fourth citation,2023,More abstract,April,4
Fifth citation,2024,Last abstract,May,5
Sixth citation,2025,Extra abstract,June,6
"""


def test_import_citation_dataset_parses_uploaded_file():
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )

    result = import_citation_dataset(
        review,
        example_csv,
    )

    assert result.row_count == 6
    assert result.column_count == 3
    assert result.dataset.review == review
    assert CitationDataset.objects.filter(review=review).count() == 1

    assert result.dataset.columns.count() == 3
    assert result.dataset.rows.count() == 6

    assert list(
        result.dataset.columns.values_list("name", flat=True).order_by("id")
    ) == ["year", "month", "day"]

    first_row = result.dataset.rows.get(order=1)
    assert first_row.title == "First citation"
    assert first_row.abstract == "An abstract"
    assert first_row.data == {
        "year": "2020",
        "month": "January",
        "day": "1",
    }


def test_import_citation_dataset_uses_bulk_inserts():
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )

    with CaptureQueriesContext(connection) as queries:
        result = import_citation_dataset(review, example_csv)

    assert result.row_count == 6
    assert result.column_count == 3

    insert_queries = [
        query["sql"]
        for query in queries
        if query["sql"].lstrip().upper().startswith("INSERT")
    ]
    assert len(insert_queries) == 3
    assert len(queries) <= 12


def submit_mappings(client, review, names, *, confirm=True, **overrides):
    mapping_page = client.get(
        reverse("citation_upload_mapping", args=[review.id])
    )
    data = {
        "form-TOTAL_FORMS": str(len(names)),
        "form-INITIAL_FORMS": str(len(names)),
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
    }
    for index, name in enumerate(names):
        data[f"form-{index}-name"] = name
        data[f"form-{index}-include"] = "on"
        if index < len(mapping_page.context["formset"].forms):
            selected = (
                mapping_page.context["formset"]
                .forms[index]["existing_column"]
                .value()
            )
            if selected:
                data[f"form-{index}-existing_column"] = selected
    data.update(overrides)
    response = client.post(
        reverse("citation_upload_mapping", args=[review.id]), data, follow=True
    )
    if confirm and response.redirect_chain:
        batch = ImportRequest.objects.get(
            review=review, status=ImportRequest.Status.PENDING
        )
        review_file_import.func(batch.pk)
        return client.post(
            reverse("citation_import_review", args=[review.id, batch.id]),
            follow=True,
        )
    return response


def test_citation_upload_creates_dataset_and_redirects(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )
    ReviewUserLink.objects.create(
        user=vanilla_user,
        review=review,
    )

    url = reverse("citation_upload", args=[review.id])

    with patch_rules(can_access_review=False):
        response = vanilla_user_client.get(url)
        assert response.status_code == 403

    uploaded_file = SimpleUploadedFile(
        "citations.csv",
        b"title,year\nFirst citation,2020\nSecond citation,2021\n",
        content_type="text/csv",
    )

    with patch_rules(can_access_review=True):
        upload_response = vanilla_user_client.post(
            url,
            {"format": "csv", "citation_file": uploaded_file},
        )
        assert upload_response.status_code == 302
        assert upload_response.url == reverse(
            "citation_upload_mapping", args=[review.id]
        )
        assert not CitationDataset.objects.filter(review=review).exists()
        pending = vanilla_user_client.session[f"citation_import_{review.id}"]
        assert pending["format"] == "csv"
        assert base64.b64decode(pending["content"]).startswith(b"title,year")
        mapping_response = vanilla_user_client.get(upload_response.url)
        assert b"Rows in uploaded file: 2" in mapping_response.content
        response = submit_mappings(
            vanilla_user_client, review, ["title", "year"]
        )

    assert response.status_code == 200
    body = response.content.decode()
    assert "citations.csv" in body
    assert "Imported" in body

    dataset = CitationDataset.objects.get(review=review)
    assert CitationDatasetColumn.objects.filter(dataset=dataset).count() == 1
    assert Citation.objects.filter(dataset=dataset).count() == 2

    rows = list(dataset.rows.all())
    assert [row.order for row in rows] == [1, 2]
    assert rows[0].title == "First citation"
    assert rows[0].abstract == ""
    assert rows[0].doi == ""
    assert rows[0].data == {"year": "2020"}
    assert f"citation_import_{review.id}" not in vanilla_user_client.session


def test_citation_upload_imports_ris_fields(vanilla_user_client, vanilla_user):
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )
    ReviewUserLink.objects.create(user=vanilla_user, review=review)
    uploaded_file = SimpleUploadedFile(
        "citations.ris",
        b"TY  - JOUR\nTI  - First citation\nAB  - First abstract\n"
        b"AU  - Doe, Jane\nAU  - Smith, John\nPY  - 2020\nER  - \n"
        b"TY  - JOUR\nTI  - Second citation\nKW  - screening\nER  - \n",
        content_type="application/x-research-info-systems",
    )

    with patch_rules(can_access_review=True):
        response = vanilla_user_client.post(
            reverse("citation_upload", args=[review.id]),
            {"format": "ris", "citation_file": uploaded_file},
        )
        mapping_page = vanilla_user_client.get(response.url)
        names = mapping_page.context["column_names"]
        response = submit_mappings(vanilla_user_client, review, names)

    assert response.status_code == 200
    dataset = CitationDataset.objects.get(review=review)
    assert set(dataset.columns.values_list("name", flat=True)) == {
        "type_of_reference",
        "authors",
        "year",
        "keywords",
    }
    first, second = dataset.rows.order_by("order")
    assert first.title == "First citation"
    assert first.abstract == "First abstract"
    assert first.data["authors"] == "Doe, Jane; Smith, John"
    assert second.title == "Second citation"
    assert second.data["year"] == ""
    assert second.data["keywords"] == "screening"


def test_citation_upload_appends_with_mapping_and_exclusion(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(title="Review", description="Description")
    ReviewUserLink.objects.create(user=vanilla_user, review=review)
    upload_url = reverse("citation_upload", args=[review.id])

    with patch_rules(can_access_review=True):
        vanilla_user_client.post(
            upload_url,
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "first.csv", b"title,year\nFirst,2020\n"
                ),
            },
        )
        submit_mappings(vanilla_user_client, review, ["title", "year"])
        dataset = CitationDataset.objects.get(review=review)
        year_column = dataset.columns.get(name="year")

        vanilla_user_client.post(
            upload_url,
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "second.csv",
                    b"heading,published,notes,skip\nSecond,2021,note,ignored\n",
                ),
            },
        )
        response = submit_mappings(
            vanilla_user_client,
            review,
            ["heading", "published", "notes", "skip"],
            **{
                "form-0-existing_column": "title",
                "form-1-existing_column": f"column:{year_column.id}",
                "form-2-name": "comment",
                "form-3-include": "",
            },
        )

    assert response.status_code == 200
    assert CitationDataset.objects.filter(review=review).count() == 1
    assert list(
        dataset.columns.values_list("name", flat=True).order_by("id")
    ) == ["year", "comment"]
    assert list(dataset.rows.values_list("order", flat=True)) == [1, 2]
    second = dataset.rows.get(order=2)
    assert second.title == "Second"
    assert second.data == {"year": "2021", "comment": "note"}
    assert f"citation_import_{review.id}" not in vanilla_user_client.session


@pytest.mark.parametrize("header", ["DOI", "identifier"])
def test_citation_mapping_supports_doi(vanilla_user_client, header):
    from my_app.model_factories import (
        CitationDatasetColumnFactory,
        CitationDatasetFactory,
    )

    dataset = CitationDatasetFactory()
    CitationDatasetColumnFactory(dataset=dataset, name="year")
    review = dataset.review
    mapping_url = reverse("citation_upload_mapping", args=[review.pk])
    with patch_rules(can_access_review=True):
        vanilla_user_client.post(
            reverse("citation_upload", args=[review.pk]),
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "citations.csv",
                    f"title,abstract,{header}\nFirst,Summary,10.1234/example\n".encode(),
                ),
            },
        )
        response = vanilla_user_client.get(mapping_url)
        form = response.context["formset"].forms[2]
        assert ("doi", "DOI") in form.fields["existing_column"].choices
        if header == "DOI":
            assert form["existing_column"].value() == "doi"
        response = submit_mappings(
            vanilla_user_client,
            review,
            ["title", "abstract", header],
            **{"form-2-existing_column": "doi"},
        )

    assert response.status_code == 200
    citation = dataset.rows.get()
    assert citation.doi == "10.1234/example"
    assert citation.data == {}
    assert list(dataset.columns.values_list("name", flat=True)) == ["year"]


def test_citation_mapping_rejects_duplicate_targets_and_preserves_file(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(title="Review", description="Description")
    ReviewUserLink.objects.create(user=vanilla_user, review=review)

    with patch_rules(can_access_review=True):
        vanilla_user_client.post(
            reverse("citation_upload", args=[review.id]),
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "citations.csv", b"one,two\na,b\n"
                ),
            },
        )
        response = submit_mappings(
            vanilla_user_client,
            review,
            ["year", "YEAR"],
        )

    assert (
        b"Multiple uploaded columns map to the same dataset column."
        in response.content
    )
    assert not CitationDataset.objects.filter(review=review).exists()
    assert f"citation_import_{review.id}" in vanilla_user_client.session


def test_citation_mapping_rejects_missing_forms(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(title="Review", description="Description")
    ReviewUserLink.objects.create(user=vanilla_user, review=review)

    with patch_rules(can_access_review=True):
        vanilla_user_client.post(
            reverse("citation_upload", args=[review.id]),
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "citations.csv", b"title,year\nFirst,2020\n"
                ),
            },
        )
        response = submit_mappings(vanilla_user_client, review, ["title"])

    assert b"The uploaded columns changed." in response.content
    assert not CitationDataset.objects.filter(review=review).exists()


def test_citation_mapping_requires_pending_upload(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(title="Review", description="Description")
    ReviewUserLink.objects.create(user=vanilla_user, review=review)
    with patch_rules(can_access_review=True):
        response = vanilla_user_client.get(
            reverse("citation_upload_mapping", args=[review.id])
        )
    assert response.status_code == 302
    assert response.url == reverse("citation_upload", args=[review.id])


def test_citation_mapping_defaults_to_matching_existing_columns(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(title="Review", description="Description")
    ReviewUserLink.objects.create(user=vanilla_user, review=review)
    dataset = CitationDataset.objects.create(review=review)
    year = CitationDatasetColumn.objects.create(dataset=dataset, name=" Year ")

    with patch_rules(can_access_review=True):
        vanilla_user_client.post(
            reverse("citation_upload", args=[review.id]),
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "citations.csv", b"YEAR,New field\n2020,value\n"
                ),
            },
        )
        response = vanilla_user_client.get(
            reverse("citation_upload_mapping", args=[review.id])
        )

    forms = response.context["formset"].forms
    assert forms[0]["existing_column"].value() == f"column:{year.id}"
    assert forms[0]["name"].value() == "YEAR"
    assert forms[0]["include"].value() is True
    assert forms[1]["existing_column"].value() == ""
    assert forms[1]["name"].value() == "New field"
    assert forms[1]["include"].value() is True
    body = response.content.decode()
    assert "Create by name" in body
    assert "Include" in body
    assert "data-column-mapping-row" in body


def test_citation_upload_can_append_ris_after_csv(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(title="Review", description="Description")
    ReviewUserLink.objects.create(user=vanilla_user, review=review)
    upload_url = reverse("citation_upload", args=[review.id])

    with patch_rules(can_access_review=True):
        vanilla_user_client.post(
            upload_url,
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile(
                    "first.csv", b"title,year\nFirst,2020\n"
                ),
            },
        )
        submit_mappings(vanilla_user_client, review, ["title", "year"])

        vanilla_user_client.post(
            upload_url,
            {
                "format": "ris",
                "citation_file": SimpleUploadedFile(
                    "second.ris",
                    b"TY  - JOUR\nTI  - Second\nPY  - 2021\nER  - \n",
                ),
            },
        )
        mapping_page = vanilla_user_client.get(
            reverse("citation_upload_mapping", args=[review.id])
        )
        response = submit_mappings(
            vanilla_user_client, review, mapping_page.context["column_names"]
        )

    assert response.status_code == 200
    dataset = CitationDataset.objects.get(review=review)
    assert list(dataset.rows.values_list("title", flat=True)) == [
        "First",
        "Second",
    ]
    assert dataset.columns.filter(name="year").count() == 1
    assert dataset.rows.get(order=2).data["year"] == "2021"


def test_citation_upload_rejects_mismatched_format(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )
    ReviewUserLink.objects.create(user=vanilla_user, review=review)
    uploaded_file = SimpleUploadedFile(
        "citations.csv", b"title\nFirst citation\n"
    )

    with patch_rules(can_access_review=True):
        response = vanilla_user_client.post(
            reverse("citation_upload", args=[review.id]),
            {"format": "ris", "citation_file": uploaded_file},
        )

    assert response.status_code == 200
    assert (
        b"File extension must match the selected format." in response.content
    )
    assert not CitationDataset.objects.filter(review=review).exists()


def test_review_detail_disables_import_button_when_dataset_exists(
    vanilla_user_client, vanilla_user
):
    review = Review.objects.create(
        title="Review",
        description="Review description",
    )
    ReviewUserLink.objects.create(
        user=vanilla_user,
        review=review,
    )
    CitationDataset.objects.create(review=review)

    with patch_rules(can_access_review=True):
        response = vanilla_user_client.get(
            reverse("review_detail", args=[review.id])
        )

    assert response.status_code == 200
    body = response.content.decode()
    assert "View dataset" in body
    assert reverse("citation_dataset_detail", args=[review.id]) in body
    assert "✓" in body


def test_file_import_can_resume_review_and_undo_decisions(
    vanilla_user_client, django_capture_on_commit_callbacks
):
    from my_app.model_factories import CitationDatasetFactory, CitationFactory

    client = vanilla_user_client
    dataset = CitationDatasetFactory()
    review = dataset.review
    existing = CitationFactory(
        dataset=dataset,
        title="Vaccine uptake among older adults",
        doi="10.1234/original",
    )
    csv = (
        b"title,doi,year\n"
        b"Exact match,10.1234/original,2020\n"
        b"Vaccine uptake among older adults: A cohort study,,2020\n"
        b"Unrelated title,10.1234/late-match,2021\n"
    )
    with patch_rules(can_access_review=True):
        client.post(
            reverse("citation_upload", args=[review.id]),
            {
                "format": "csv",
                "citation_file": SimpleUploadedFile("reviews.csv", csv),
            },
        )
        with patch(
            "my_app.tasks.file_citation_import.review_file_import"
        ) as task:
            with django_capture_on_commit_callbacks(execute=True):
                waiting = submit_mappings(
                    client, review, ["title", "doi", "year"], confirm=False
                )
        batch = ImportRequest.objects.get(review=review)
        task.enqueue.assert_called_once_with(batch.pk)
        args = [review.id, batch.pk]
        detail = reverse("citation_import_detail", args=args)
        review_url = reverse("citation_import_review", args=args)
        assert b"every 2s" in waiting.content
        assert dataset.rows.count() == 1
        assert batch.prospective_citations.count() == 3

        review_file_import.func(batch.pk)
        poll = client.get(detail + "?wait=1", HTTP_HX_REQUEST="true")
        assert poll["HX-Redirect"] == review_url
        home = client.get(reverse("review_detail", args=[review.id]))
        assert detail.encode() in home.content
        page = client.get(review_url)
        assert b"1 to review on this page" in page.content
        assert b"Existing citations" in page.content
        assert b"Similar title" in page.content
        assert detail.encode() in page.content
        assert client.post(review_url).url == review_url
        assert dataset.rows.count() == 1

        machine_match = batch.prospective_citations.get(
            is_machine_identified_duplicate=True
        )
        assert machine_match.decision is None
        batch.refresh_from_db()
        assert [
            machine_match.pk,
            True,
            existing.pk,
            "shared_identifier",
        ] in batch.match_groups[0]
        machine_url = reverse(
            "citation_import_decision", args=[*args, 1, machine_match.pk]
        )
        assert (
            client.post(machine_url, {"decision": "keep"}).status_code == 302
        )
        machine_match.refresh_from_db()
        assert machine_match.is_machine_identified_duplicate
        assert machine_match.decision == "keep"
        assert (
            client.post(machine_url, {"decision": "pending"}).status_code
            == 302
        )
        machine_match.refresh_from_db()
        assert machine_match.decision is None

        row = batch.prospective_citations.get(decision="pending")
        decision_url = reverse(
            "citation_import_decision", args=[*args, 1, row.id]
        )
        assert (
            client.post(decision_url, {"decision": "invalid"}).status_code
            == 400
        )
        for decision, feedback in [
            ("duplicate", b"Marked as duplicate."),
            ("pending", b"Decision undone."),
            ("keep", b"Kept for import."),
            ("duplicate", b"Marked as duplicate."),
        ]:
            response = client.post(
                decision_url, {"decision": decision}, HTTP_HX_REQUEST="true"
            )
            assert response.status_code == 200
            assert feedback in response.content
            assert b"autofocus" in response.content
            assert b'hx-swap-oob="true"' in response.content
        # This match arrived after preparation, so the keep decision still applies.
        CitationFactory(dataset=dataset, doi="10.1234/late-match")
        assert client.post(review_url).url == detail
        assert client.post(review_url).url == detail

    batch.refresh_from_db()
    assert existing.pk in dataset.rows.values_list("pk", flat=True)
    imported = dataset.rows.get(request=batch)
    assert imported.title == "Unrelated title"
    assert imported.source == "manual_csv"
    assert set(
        batch.prospective_citations.values_list("title", "decision")
    ) == {
        ("Exact match", None),
        ("Vaccine uptake among older adults: A cohort study", "duplicate"),
    }

    with patch_rules(can_access_review=False):
        assert client.get(detail).status_code == 403
        assert (
            client.post(decision_url, {"decision": "keep"}).status_code == 403
        )
    with patch_rules(can_access_review=True):
        wrong_review = CitationDatasetFactory().review
        assert (
            client.get(
                reverse(
                    "citation_import_detail", args=[wrong_review.id, batch.pk]
                )
            ).status_code
            == 404
        )


def test_failed_import_poll_stops_and_group_pagination_is_stable(
    vanilla_user_client,
    monkeypatch,
):
    from my_app.model_factories import CitationDatasetFactory
    from my_app.models import ProspectiveCitation

    monkeypatch.setattr(
        "my_app.views.citation_file_review.GROUPS_PER_PAGE", 25
    )
    dataset = CitationDatasetFactory()
    args = [dataset.review_id]
    batch = ImportRequest.objects.create(
        review=dataset.review,
        dataset=dataset,
        filename="references.ris",
        status="failed",
    )
    args.append(batch.pk)
    detail = reverse("citation_import_detail", args=args)
    with patch_rules(can_access_review=True):
        response = vanilla_user_client.get(
            detail + "?wait=1", HTTP_HX_REQUEST="true"
        )
        assert b"Duplicate checking failed" in response.content
        assert b"hx-trigger" not in response.content

    rows = ProspectiveCitation.objects.bulk_create(
        [
            ProspectiveCitation(
                request=batch, decision="pending", title=f"Citation {i}"
            )
            for i in range(52)
        ]
    )
    batch.match_groups = [
        [[left.id, False, right.id, "similar_title"]]
        for left, right in zip(rows[::2], rows[1::2])
    ]
    batch.status = "ready"
    batch.save(update_fields=["match_groups", "status"])
    with patch_rules(can_access_review=True):
        url = reverse("citation_import_review", args=args)
        first = vanilla_user_client.get(url)
        assert b"50 to review on this page" in first.content
        assert b'id="duplicate-group-26"' not in first.content
        last = vanilla_user_client.get(url + "?page=2")
        assert b"2 to review on this page" in last.content
        assert b"52 total" in last.content
        assert b'id="duplicate-group-26"' in last.content
        decision = reverse(
            "citation_import_decision", args=[*args, 26, rows[-1].id]
        )
        assert vanilla_user_client.post(
            decision, {"decision": "keep"}
        ).url == (url + "?page=2#duplicate-group-26")
        last = vanilla_user_client.get(url + "?page=2")
        assert b"51 total" in last.content
        assert b'id="duplicate-group-26"' in last.content


@pytest.mark.parametrize("status", ImportRequest.Status.values)
def test_cancel_file_import_requires_confirmation_and_unimported_status(
    vanilla_user_client, status
):
    from my_app.model_factories import CitationDatasetFactory, CitationFactory
    from my_app.models import CitationSource, ProspectiveCitation

    dataset = CitationDatasetFactory()
    citation = CitationFactory(dataset=dataset)
    batch = ImportRequest.objects.create(
        review=dataset.review,
        dataset=dataset,
        filename="citations.csv",
        status=status,
    )
    staged = ProspectiveCitation.objects.create(
        request=batch,
        source=CitationSource.MANUAL_CSV,
        title="Staged citation",
    )
    url = reverse("citation_import_cancel", args=[dataset.review_id, batch.pk])
    with patch_rules(can_access_review=False):
        assert (
            vanilla_user_client.post(url, {"confirm": "on"}).status_code == 403
        )

    with patch_rules(can_access_review=True):
        response = vanilla_user_client.post(url)
        assert response.status_code == (
            404 if status == ImportRequest.Status.IMPORTED else 200
        )
        assert ImportRequest.objects.filter(pk=batch.pk).exists()

        response = vanilla_user_client.post(url, {"confirm": "on"})
        if status == ImportRequest.Status.IMPORTED:
            assert response.status_code == 404
            assert ImportRequest.objects.filter(pk=batch.pk).exists()
        else:
            assert response.status_code == 302
            assert not ImportRequest.objects.filter(pk=batch.pk).exists()
            assert not ProspectiveCitation.objects.filter(
                pk=staged.pk
            ).exists()
            review_file_import.func(batch.pk)
        assert Citation.objects.filter(pk=citation.pk).exists()
