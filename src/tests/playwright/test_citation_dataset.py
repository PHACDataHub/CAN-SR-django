import re

from django.db import transaction
from django.urls import reverse

import pytest
from playwright.sync_api import expect

from my_app import models
from my_app.model_factories import (
    CitationDatasetColumnFactory,
    CitationDatasetFactory,
    CitationFactory,
)


@pytest.fixture
def citation_dataset(admin_user, force_login):
    dataset = CitationDatasetFactory(review__title="Community health review")
    column = CitationDatasetColumnFactory(
        dataset=dataset, name="Publication year"
    )
    citation = CitationFactory(
        dataset=dataset,
        title="Community health outreach in rural areas",
        abstract="A study of access to community health services in rural areas.",
        doi="10.1234/community-health",
        data={column.name: "2023"},
    )
    force_login(admin_user)
    return dataset, column, citation


def test_add_and_edit_citation(page, citation_dataset, save_screenshot):
    dataset, column, original = citation_dataset
    dataset_url = reverse("citation_dataset_detail", args=[dataset.review_id])
    year = page.locator(f'[name="columns-{column.pk}-value"]')

    page.goto(dataset_url)
    expect(page.get_by_role("link", name="Export to Excel")).to_have_attribute(
        "href", reverse("citation_dataset_excel", args=[dataset.review_id])
    )
    save_screenshot("table")
    page.get_by_role("link", name="Manually add citation").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "Manually add citation"
    )
    page.locator('[name="title"]').fill("Mobile health clinics")
    page.locator('[name="abstract"]').fill(
        "An evaluation of mobile clinics in underserved communities."
    )
    page.locator('[name="doi"]').fill("10.1234/mobile-clinics")
    year.fill("2024")
    save_screenshot("add-form")
    page.get_by_role("button", name="Save citation").click()
    expect(page.locator("dl")).to_contain_text("Mobile health clinics")

    citation = dataset.rows.get(title="Mobile health clinics")
    detail_url = reverse(
        "citation_detail", args=[dataset.review_id, citation.pk]
    )
    expect(page).to_have_url(detail_url)
    assert citation.order == original.order + 1
    assert citation.data == {column.name: "2024"}

    page.goto(dataset_url)
    page.get_by_role("link", name=f"#{citation.pk} {citation.title}").click()
    expect(page).to_have_url(detail_url)
    details = page.locator("dl")
    for value in [
        f"#{citation.pk} {citation.title}",
        citation.abstract,
        citation.doi,
        "2024",
    ]:
        expect(details).to_contain_text(value)
    save_screenshot("detail")

    page.get_by_role("link", name="Edit citation").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(
        f"Edit citation #{citation.pk}"
    )
    expect(year).to_have_value("2024")
    save_screenshot("edit-form")
    year.fill("2025")
    page.get_by_role("button", name="Save citation").click()
    expect(page).to_have_url(detail_url)
    expect(details).to_contain_text("2025")
    citation.refresh_from_db()
    assert citation.data == {column.name: "2025"}


def test_delete_citation_requires_confirmation(
    page, citation_dataset, save_screenshot
):
    dataset, _, citation = citation_dataset
    dataset_url = reverse("citation_dataset_detail", args=[dataset.review_id])
    detail_url = reverse(
        "citation_detail", args=[dataset.review_id, citation.pk]
    )
    delete_url = reverse(
        "delete_citation", args=[dataset.review_id, citation.pk]
    )
    citation_label = f"#{citation.pk} {citation.title}"
    citation_row = dataset.rows.filter(pk=citation.pk)

    page.goto(detail_url)
    delete = page.locator(f'button[hx-get="{delete_url}"]')
    modal = page.locator("#delete-citation-modal")
    confirm = modal.locator('button[type="submit"]')
    checkbox = modal.get_by_role("checkbox")

    delete.click()
    expect(modal).to_be_visible()
    expect(modal).to_contain_text(citation_label)
    save_screenshot("confirmation")
    modal.locator(".modal-footer [data-modal-close]").click()
    expect(modal).to_be_hidden()
    assert citation_row.exists()

    delete.click()
    confirm.click()
    expect(modal.locator('[name="confirm"]:invalid')).to_be_focused()
    assert citation_row.exists()

    with transaction.atomic():
        with transaction.atomic():
            checkbox.check()
            confirm.click()
            expect(page).to_have_url(dataset_url)
            expect(
                page.get_by_text("Citation deleted.", exact=True)
            ).to_be_visible()
            expect(
                page.get_by_role("link", name=citation_label)
            ).to_have_count(0)
            assert not citation_row.exists()
            save_screenshot("deleted")

        assert not citation_row.exists()
        transaction.set_rollback(True)

    assert citation_row.exists()
    page.reload()
    expect(page.get_by_role("link", name=citation_label)).to_be_visible()
    save_screenshot("restored")


def test_file_import_review_resumes_and_confirms(
    page, citation_dataset, save_screenshot
):
    from my_app.tasks.file_citation_import import review_file_import

    dataset, _, original = citation_dataset
    page.set_viewport_size({"width": 1280, "height": 1150})
    cohort = f"{original.title}: A cohort study"
    follow_up = f"{original.title}: A follow-up study"
    page.goto(reverse("citation_upload", args=[dataset.review_id]))
    page.locator('input[type="file"]').set_input_files(
        {
            "name": "community.csv",
            "mimeType": "text/csv",
            "buffer": (
                "title,abstract\n"
                f"{cohort},Cohort study abstract\n"
                f"{follow_up},Follow-up study abstract\n"
                "Another study,Summary\n"
            ).encode(),
        }
    )
    page.get_by_role("button", name="Continue to column mapping").click()
    page.get_by_role("button", name="Review import").click()
    expect(
        page.get_by_text("Checking for duplicates.", exact=False)
    ).to_be_visible()
    save_screenshot("waiting")

    batch = models.ImportRequest.objects.get(dataset=dataset)
    review_file_import.func(batch.pk)
    expect(page.get_by_role("heading", level=1)).to_have_text(
        "Review duplicates"
    )
    group = page.get_by_role("region", name="Group 1")
    heading = group.get_by_role("heading", name="Group 1")
    cohort_row = group.get_by_role("listitem").filter(
        has=page.get_by_text(cohort, exact=True)
    )
    mark_cohort = group.get_by_role(
        "button", name=f"Mark as duplicate: {cohort}"
    )
    keep_cohort = group.get_by_role(
        "button", name=f"Keep for import: {cohort}"
    )
    confirm = page.get_by_role("button", name="Confirm import")

    cohort_row.get_by_text("Citation details", exact=True).click()
    expect(cohort_row.get_by_text("Cohort study abstract")).to_be_visible()
    expect(confirm).to_be_disabled()
    save_screenshot("expanded-citation-group", element=group)

    mark_cohort.click()
    expect(heading).to_be_focused()
    expect(cohort_row).to_be_hidden()
    group.get_by_text("Marked duplicate (1)", exact=True).click()
    expect(cohort_row).to_be_visible()
    save_screenshot("marked-duplicate-expanded", element=group)

    keep_cohort.click()
    expect(heading).to_be_focused()
    expect(
        group.get_by_role("heading", name="Kept for confirmation")
    ).to_be_visible()
    expect(
        group.get_by_text("Marked duplicate (1)", exact=True)
    ).to_have_count(0)
    save_screenshot("moved-to-keeping", element=group)

    mark_cohort.click()
    group.get_by_role("button", name=f"Keep for import: {follow_up}").click()
    expect(heading).to_be_focused()
    expect(confirm).to_be_enabled()
    group.get_by_text("Show records and change decisions").click()
    group.get_by_text("Marked duplicate (1)", exact=True).click()
    expect(cohort_row).to_be_visible()
    save_screenshot("resolved-group-expanded", element=group)
    expect(
        page.get_by_text(
            "Rows without possible matches are kept automatically.",
            exact=False,
        )
    ).to_be_visible()
    save_screenshot("ready-to-confirm")

    detail_url = reverse(
        "citation_import_detail", args=[dataset.review_id, batch.pk]
    )
    review_url = reverse(
        "citation_import_review", args=[dataset.review_id, batch.pk]
    )
    page.goto(reverse("review_detail", args=[dataset.review_id]))
    import_card = page.locator(".card").filter(
        has=page.get_by_role("heading", name="Import references and criteria")
    )
    import_link = import_card.get_by_role("link", name="community.csv")
    expect(import_link).to_have_attribute("href", detail_url)
    expect(import_card).to_contain_text("Not imported · Ready · 3 staged")
    expect(import_card).to_contain_text(
        "Citations currently in the dataset: 1"
    )
    save_screenshot("review-home-import-links")

    page.goto(reverse("citation_dataset_detail", args=[dataset.review_id]))
    expect(
        page.get_by_text(
            "Staged rows appear here after you confirm their import.",
            exact=False,
        )
    ).to_be_visible()
    save_screenshot("dataset-during-staging")
    page.get_by_role("link", name="View citation imports").click()
    expect(import_link).to_be_visible()
    import_link.click()
    expect(page.get_by_role("heading", level=1)).to_have_text("community.csv")
    resume = page.get_by_role("link", name="Review and confirm import")
    expect(resume).to_have_attribute("href", review_url)
    expect(
        page.get_by_role("term").filter(has_text="Rows still staged")
    ).to_be_visible()
    expect(
        page.get_by_text("Confirm the import to add kept rows to the dataset.")
    ).to_be_visible()
    save_screenshot("import-details-ready")

    resume.click()
    expect(page.get_by_text("All decisions made.")).to_be_visible()
    confirm.click()
    expect(page).to_have_url(detail_url)
    expect(page.get_by_role("link", name="View dataset")).to_be_visible()
    expect(
        page.get_by_role("term").filter(
            has_text="Rows imported into the dataset"
        )
    ).to_be_visible()
    save_screenshot("import-details-confirmed")
    page.goto(reverse("review_detail", args=[dataset.review_id]))
    expect(import_card).to_contain_text(
        "Imported · 2 imported · 1 marked as duplicate"
    )
    expect(import_card).to_contain_text(
        "Citations currently in the dataset: 3"
    )
    save_screenshot("review-home-import-confirmed")
    assert list(
        dataset.rows.filter(request=batch).values_list("title", flat=True)
    ) == [follow_up, "Another study"]


@pytest.fixture
def paginated_file_import(citation_dataset):
    dataset, _, original = citation_dataset
    batch = models.ImportRequest.objects.create(
        review=dataset.review,
        dataset=dataset,
        filename="pagination.csv",
        status=models.ImportRequest.Status.READY,
        file_counts={"uploaded": 5, "automatic": 0},
    )
    rows = models.ProspectiveCitation.objects.bulk_create(
        [
            models.ProspectiveCitation(
                request=batch,
                title=f"{original.title}: Report {number}",
                decision=models.ProspectiveCitation.Decision.PENDING,
            )
            for number in range(1, 6)
        ]
    )
    batch.match_groups = [
        [[row.pk, True, original.pk, "similar_title"]] for row in rows
    ]
    batch.save(update_fields=["match_groups"])
    return reverse(
        "citation_import_review", args=[dataset.review_id, batch.pk]
    )


def test_file_import_pagination_one_page(
    page, paginated_file_import, monkeypatch, save_screenshot
):
    monkeypatch.setattr("my_app.views.citation_file_review.GROUPS_PER_PAGE", 5)
    page.goto(paginated_file_import)
    expect(
        page.get_by_role("navigation", name="Duplicate groups")
    ).to_have_count(0)
    expect(
        page.get_by_role("region", name=re.compile(r"^Group [0-9]+$"))
    ).to_have_count(5)
    expect(
        page.get_by_text("5 to review on this page · 5 total")
    ).to_be_visible()
    save_screenshot("single-page")


def test_file_import_pagination_navigation(
    page, paginated_file_import, monkeypatch, save_screenshot
):
    monkeypatch.setattr("my_app.views.citation_file_review.GROUPS_PER_PAGE", 2)
    page.goto(paginated_file_import)
    nav = page.get_by_role("navigation", name="Duplicate groups")
    previous = nav.get_by_role("link", name="Previous page")
    next_page = nav.get_by_role("link", name="Next page")
    groups = page.get_by_role("heading", name=re.compile(r"^Group [0-9]+$"))

    expect(nav).to_contain_text("Page 1 of 3")
    expect(previous).to_have_count(0)
    expect(next_page).to_have_attribute(
        "href", f"{paginated_file_import}?page=2"
    )
    expect(groups).to_have_text(["Group 1", "Group 2"])
    save_screenshot("first-page")

    next_page.click()
    expect(nav).to_contain_text("Page 2 of 3")
    expect(previous).to_have_attribute(
        "href", f"{paginated_file_import}?page=1"
    )
    expect(next_page).to_have_attribute(
        "href", f"{paginated_file_import}?page=3"
    )
    expect(groups).to_have_text(["Group 3", "Group 4"])
    save_screenshot("middle-page")

    next_page.click()
    expect(page).to_have_url(f"{paginated_file_import}?page=3")
    expect(nav).to_contain_text("Page 3 of 3")
    expect(next_page).to_have_count(0)
    expect(groups).to_have_text(["Group 5"])
    expect(
        page.get_by_text("1 to review on this page · 5 total")
    ).to_be_visible()
    save_screenshot("last-page-via-next")

    previous.click()
    expect(groups).to_have_text(["Group 3", "Group 4"])
    previous.click()
    expect(page).to_have_url(f"{paginated_file_import}?page=1")
    expect(previous).to_have_count(0)
    expect(groups).to_have_text(["Group 1", "Group 2"])
    save_screenshot("first-page-via-previous")


def test_next_unresolved_group_focuses_across_pages(
    page, paginated_file_import, monkeypatch, save_screenshot
):
    monkeypatch.setattr("my_app.views.citation_file_review.GROUPS_PER_PAGE", 2)
    page.goto(paginated_file_import)
    first = page.get_by_role("region", name="Group 1", exact=True)
    second = page.get_by_role("region", name="Group 2", exact=True)
    top_jump = page.locator("#next-unresolved-group-top").get_by_role(
        "link", name="Next unresolved group"
    )
    bottom_jump = page.locator("#next-unresolved-group-bottom").get_by_role(
        "link", name="Next unresolved group"
    )
    for group in (first, second):
        expect(
            group.get_by_role("link", name="Next unresolved group")
        ).to_have_count(0)
    expect(
        page.get_by_text("Unresolved groups on this page", exact=False)
    ).to_have_count(0)

    top_jump.click()
    expect(first.get_by_role("heading", name="Group 1")).to_be_focused()
    bottom_jump.click()
    expect(second.get_by_role("heading", name="Group 2")).to_be_focused()
    expect(second.get_by_text("Pending 1 decision")).to_have_class(
        "fw-bold text-danger"
    )
    save_screenshot("same-page-focus", element=second)

    second.get_by_role("button", name="Keep for import", exact=False).click()
    expect(
        second.get_by_text("All decisions made.", exact=False)
    ).to_have_class("fw-bold text-success")
    expect(
        page.get_by_text("1 to review on this page · 4 total")
    ).to_be_visible()
    jump_url = f"{paginated_file_import}?page=2#duplicate-group-heading-3"
    for jump in (top_jump, bottom_jump):
        expect(jump).to_have_attribute("href", jump_url)
    save_screenshot("top-next-control", element=top_jump)
    save_screenshot("bottom-next-control", element=bottom_jump)

    bottom_jump.click()
    expect(page.get_by_role("heading", name="Group 3")).to_be_focused()
    expect(page).to_have_url(jump_url)
    save_screenshot("next-page-focus")

    page.goto(f"{paginated_file_import}?page=3#duplicate-group-heading-5")
    top_jump.click()
    expect(first.get_by_role("heading", name="Group 1")).to_be_focused()
    expect(page).to_have_url(
        f"{paginated_file_import}?page=1#duplicate-group-heading-1"
    )
    save_screenshot("wrapped-to-first-page")


def test_only_unresolved_group_can_be_reached_from_every_page(
    page, paginated_file_import, monkeypatch, save_screenshot
):
    monkeypatch.setattr("my_app.views.citation_file_review.GROUPS_PER_PAGE", 1)
    batch = models.ImportRequest.objects.get(filename="pagination.csv")
    batch.match_groups = batch.match_groups[:4]
    batch.save(update_fields=["match_groups"])
    pending_id = batch.match_groups[1][0][0]
    batch.prospective_citations.exclude(pk=pending_id).update(
        decision=models.ProspectiveCitation.Decision.KEEP
    )
    top = page.locator("#next-unresolved-group-top").get_by_role("link")
    bottom = page.locator("#next-unresolved-group-bottom").get_by_role("link")

    for number in (1, 2, 3, 4):
        page.goto(f"{paginated_file_import}?page={number}")
        expect(top).to_be_visible()
        expect(bottom).to_be_visible()
        if number == 3:
            save_screenshot("page-three-jump-available")
        bottom.click()
        expect(page).to_have_url(
            f"{paginated_file_import}?page=2#duplicate-group-heading-2"
        )
        expect(page.get_by_role("heading", name="Group 2")).to_be_focused()
        for jump in (top, bottom):
            expect(jump).to_be_visible()
            expect(jump).to_have_attribute(
                "href", "#duplicate-group-heading-2"
            )

    page.get_by_role("button", name="Keep for import", exact=False).click()
    expect(top).to_have_count(0)
    expect(bottom).to_have_count(0)
    expect(page.get_by_role("button", name="Confirm import")).to_be_enabled()
    save_screenshot("all-decisions-made")
