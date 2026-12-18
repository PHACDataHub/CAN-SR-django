from django.db import transaction
from django.urls import reverse

import pytest
from playwright.sync_api import expect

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
