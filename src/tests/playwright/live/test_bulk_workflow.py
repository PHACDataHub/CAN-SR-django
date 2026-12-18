from datetime import timedelta

from django.db import transaction
from django.tasks import TaskResultStatus
from django.urls import reverse
from django.utils import timezone

from django_tasks_db.models import DBTaskResult
from playwright.sync_api import expect

from my_app.model_factories import (
    BulkWorkflowRequestFactory,
    CitationValidationFactory,
)
from my_app.models import BulkWorkflowRequest, ScreeningActions
from my_app.services.phase2_workflow import (
    QueueBulkWorkflowService,
    check_citation_workflow_result,
)
from my_app.views.screening.workflows import bulk_workflow_status_url
from tests.bulk_workflow_cases import bulk_context


def test_screening_list_opens_and_refreshes_recent_workflow(
    page, admin_user, force_login, save_screenshot
):
    review, citations, _, option = bulk_context(1, count=1)
    option.screening_action = ScreeningActions.ScreenIn
    option.save(update_fields=["screening_action"])
    citation = citations[0]
    citation.doi = "10.1234/example"
    citation.save(update_fields=["doi"])
    CitationValidationFactory(citation=citation)

    queued_checks = DBTaskResult.objects.filter(
        task_path="my_app.tasks.phase2_workflow.check_citation_workflow"
    )
    with transaction.atomic():
        bulk = QueueBulkWorkflowService(
            review,
            requested_by=admin_user,
            should_process_pdf=False,
            should_run_l2=False,
        ).perform()
        child = bulk.citation_requests.get()
        assert not queued_checks.exists()
    assert queued_checks.get().args_kwargs["kwargs"]["request_id"] == child.pk
    check_citation_workflow_result(child.pk)
    task = child.task_links.get().task

    old = BulkWorkflowRequestFactory(
        review=review, phase=2, status="completed"
    )
    BulkWorkflowRequest.objects.filter(pk=old.pk).update(
        requested_at=timezone.now() - timedelta(hours=13)
    )

    force_login(admin_user)
    list_url = reverse("l2_citations_list", args=[review.pk])
    page.goto(list_url)
    expect(
        page.locator(f'a[href="{bulk_workflow_status_url(old)}"]')
    ).to_have_count(0)
    page.locator(f'a[href="{bulk_workflow_status_url(bulk)}"]').click()
    modal = page.locator("#bulk-workflow-status-modal")
    table = modal.locator("table")
    download_row = table.get_by_role("row", name="PDF download")
    expect(
        download_row.get_by_role("cell", name=TaskResultStatus.READY.label)
    ).to_be_visible()
    expect(page).to_have_url(list_url)
    save_screenshot("queued-after-commit")
    original_modal = modal.element_handle()

    task.status = TaskResultStatus.SUCCESSFUL
    task.save(update_fields=["status"])
    modal.get_by_role("button", name="Refresh status").click()
    expect(
        download_row.get_by_role(
            "cell", name=TaskResultStatus.SUCCESSFUL.label
        )
    ).to_be_visible()
    assert modal.evaluate(
        "(current, original) => current === original", original_modal
    )
    save_screenshot("workflow-refreshed")
    modal.locator(".modal-footer [data-modal-close]").click()
    expect(modal).to_be_hidden()
