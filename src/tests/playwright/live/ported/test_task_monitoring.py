from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

import pytest
from django_tasks_db.compat import TaskResultStatus
from django_tasks_db.models import DBTaskResult, get_date_max
from playwright.sync_api import expect

from my_app.model_factories import (
    BulkWorkflowRequestFactory,
    Phase2CitationWorkflowRequestFactory,
)
from my_app.models import BulkWorkflowRequest
from my_app.models.workflow import WorkflowStatus
from my_app.views.task_monitoring import TaskListView
from tests.playwright.browser_actions import set_viewport

SCREENING = "my_app.tasks.l1_screening.process_l1_screening_task"
SHORT_SCREENING = "l1_screening.process_l1_screening_task"
EXTRACTION = (
    "my_app.tasks.parameter_extraction.process_parameter_extraction_task"
)
WORKFLOW = "my_app.tasks.phase2_workflow.check_citation_workflow"


@pytest.fixture
def task_rows():
    now = timezone.now()
    created = DBTaskResult.objects.bulk_create(
        [
            DBTaskResult(
                task_path=path,
                status=status,
                started_at=started,
                finished_at=finished,
                backend_name="default",
                run_after=get_date_max(),
                args_kwargs={"args": [42], "kwargs": {"review_id": 7}},
            )
            for path, status, started, finished in [
                (SCREENING, TaskResultStatus.READY, None, None),
                (
                    EXTRACTION,
                    TaskResultStatus.RUNNING,
                    now - timedelta(seconds=8),
                    None,
                ),
                (
                    WORKFLOW,
                    TaskResultStatus.FAILED,
                    now - timedelta(seconds=35),
                    now - timedelta(seconds=20),
                ),
            ]
        ]
    )
    DBTaskResult.objects.filter(pk__in=[task.pk for task in created]).update(
        enqueued_at=now - timedelta(seconds=45)
    )


def test_admin_filters_background_tasks(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    task_rows,
    request,
):
    from tests.playwright.browser_actions import By
    from tests.playwright.browser_actions import Conditions as ec
    from tests.playwright.browser_actions import WebDriverWait

    request.addfinalizer(lambda: set_viewport(driver))
    driver.execute_cdp_cmd(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": 1280,
            "height": 1050,
            "deviceScaleFactor": 1,
            "mobile": False,
        },
    )
    wait = WebDriverWait(driver, 10)
    force_login(admin_user)
    driver.get(live_server.url + reverse("review_list"))
    driver.find_element(By.ID, "navbarDropdown").click()
    wait.until(
        ec.element_to_be_clickable((By.LINK_TEXT, "Background tasks"))
    ).click()

    rows = (By.CSS_SELECTOR, "#content tbody tr")
    assert len(wait.until(ec.visibility_of_all_elements_located(rows))) == 3
    assert driver.find_element(By.ID, "result-count").text == "Showing 3 of 3"
    assert save_screenshot(driver, "task-monitoring-admin-list").is_file()

    task_input = driver.page.locator("#content input[role='combobox']")
    task_input.press_sequentially("screening")
    option = (
        By.XPATH,
        f"//*[@role='listbox']//*[@role='option'][normalize-space(.)='{SHORT_SCREENING}']",
    )
    wait.until(ec.visibility_of_element_located(option))
    assert save_screenshot(
        driver, "task-monitoring-name-autocomplete", preserve_focus=True
    ).is_file()
    wait.until(ec.element_to_be_clickable(option)).click()
    wait.until(
        ec.presence_of_element_located(
            (By.CSS_SELECTOR, f"input[name='task_name'][value='{SCREENING}']")
        )
    )

    status = driver.find_element(By.NAME, "status")
    assert status.get_property("multiple")
    status.handle.select_option(
        [TaskResultStatus.READY, TaskResultStatus.FAILED]
    )
    driver.find_element(
        By.CSS_SELECTOR, "#content button[type='submit']"
    ).click()
    filtered = wait.until(ec.visibility_of_all_elements_located(rows))
    assert len(filtered) == 1
    assert filtered[0].find_element(By.TAG_NAME, "th").text == SHORT_SCREENING
    assert driver.find_element(By.ID, "result-count").text == "Showing 1 of 1"
    assert save_screenshot(driver, "task-monitoring-admin-filtered").is_file()

    filtered[0].find_element(By.TAG_NAME, "a").click()
    wait.until(
        ec.url_contains("/phac_admin/django_tasks_database/dbtaskresult/")
    )
    expect(driver.page.locator("#content")).to_contain_text("review_id")


def test_signed_in_user_sees_task_summary(
    live_server, driver, vanilla_user, force_login, save_screenshot, task_rows
):
    from tests.playwright.browser_actions import By
    from tests.playwright.browser_actions import Conditions as ec
    from tests.playwright.browser_actions import WebDriverWait

    wait = WebDriverWait(driver, 10)
    force_login(vanilla_user)
    driver.get(live_server.url + reverse("review_list"))
    driver.find_element(By.ID, "navbarDropdown").click()
    menu = wait.until(
        ec.visibility_of_element_located((By.CSS_SELECTOR, ".dropdown-menu"))
    )
    assert not menu.find_elements(By.LINK_TEXT, "Background tasks")
    menu.find_element(By.LINK_TEXT, "System status").click()

    totals = wait.until(
        ec.visibility_of_all_elements_located(
            (By.CSS_SELECTOR, "#content tfoot td")
        )
    )
    assert [cell.text for cell in totals] == ["1", "1", "0", "1"]
    content = driver.find_element(By.ID, "content").text
    assert "review_id" not in content
    assert SHORT_SCREENING in content
    assert SCREENING not in content
    assert save_screenshot(driver, "task-monitoring-summary").is_file()

    driver.get(live_server.url + reverse("task_list"))
    assert "Forbidden" in driver.title


def test_admin_pages_through_filtered_tasks(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    task_rows,
    monkeypatch,
):
    from tests.playwright.browser_actions import By
    from tests.playwright.browser_actions import Conditions as ec
    from tests.playwright.browser_actions import WebDriverWait

    monkeypatch.setattr(TaskListView, "paginate_by", 1)
    wait = WebDriverWait(driver, 10)
    force_login(admin_user)
    yesterday = timezone.localdate() - timedelta(days=1)
    queued_after = f"{yesterday.isoformat()}T00:00:01"
    url = reverse(
        "task_list",
        query={"sort": "task_path", "queued_after": queued_after},
    )
    row = (By.CSS_SELECTOR, "#content tbody tr")
    pagination = (By.CSS_SELECTOR, "nav[aria-label='Task pages']")

    driver.execute_cdp_cmd(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": 1280,
            "height": 1000,
            "deviceScaleFactor": 1,
            "mobile": False,
        },
    )
    try:
        driver.get(live_server.url + url)
        assert (
            wait.until(ec.visibility_of_element_located(row))
            .find_element(By.TAG_NAME, "th")
            .text
            == SHORT_SCREENING
        )
        controls = driver.find_element(*pagination)
        assert "Page 1 of 3" in controls.text
        assert (
            driver.find_element(By.ID, "result-count").text == "Showing 1 of 3"
        )
        assert save_screenshot(driver, "task-monitoring-page-1").is_file()

        controls.find_element(By.LINK_TEXT, "Next").click()
        assert (
            wait.until(ec.visibility_of_element_located(row))
            .find_element(By.TAG_NAME, "th")
            .text
            == "parameter_extraction.process_parameter_extraction_task"
        )
        controls = driver.find_element(*pagination)
        assert "Page 2 of 3" in controls.text
        assert (
            driver.find_element(By.NAME, "queued_after").get_property("value")
            == queued_after
        )
        assert save_screenshot(driver, "task-monitoring-page-2").is_file()

        controls.find_element(By.LINK_TEXT, "Previous").click()
        assert (
            wait.until(ec.visibility_of_element_located(row))
            .find_element(By.TAG_NAME, "th")
            .text
            == SHORT_SCREENING
        )
    finally:
        set_viewport(driver)


def test_admin_monitors_workflows(
    live_server, driver, admin_user, force_login, save_screenshot
):
    from tests.playwright.browser_actions import By
    from tests.playwright.browser_actions import Conditions as ec
    from tests.playwright.browser_actions import Select, WebDriverWait

    wait = WebDriverWait(driver, 10)
    result_count = (By.ID, "result-count")
    apply_filters = (
        By.CSS_SELECTOR,
        "#content details form button[type='submit']",
    )

    bulk = BulkWorkflowRequestFactory(
        phase=BulkWorkflowRequest.Phase.L2, requested_by=admin_user
    )
    older = BulkWorkflowRequestFactory(
        review=bulk.review,
        phase=BulkWorkflowRequest.Phase.L1,
        status=WorkflowStatus.COMPLETED,
        finished_at=timezone.now(),
    )
    BulkWorkflowRequest.objects.filter(pk=older.pk).update(
        requested_at=timezone.now() - timedelta(hours=13)
    )
    child = Phase2CitationWorkflowRequestFactory(
        bulk_request=bulk,
        citation__dataset__review=bulk.review,
        citation__title="Example review citation",
        requested_by=admin_user,
        should_download_pdf=False,
        status=WorkflowStatus.FAILED,
        error="PDF processing failed.",
        finished_at=timezone.now(),
    )
    Phase2CitationWorkflowRequestFactory(
        citation__dataset=child.citation.dataset
    )

    force_login(admin_user)
    driver.get(live_server.url + reverse("task_list"))
    driver.find_element(By.LINK_TEXT, "Bulk workflows").click()
    assert driver.find_element(By.ID, "result-count").text == "Showing 2 of 2"
    assert save_screenshot(driver, "bulk-workflow-monitoring").is_file()
    modal_locator = (By.ID, "bulk-workflow-status-modal")
    driver.find_element(By.LINK_TEXT, str(older.pk)).click()
    modal = wait.until(ec.visibility_of_element_located(modal_locator))
    assert "Phase 1 workflow status" in modal.text
    modal.find_element(
        By.CSS_SELECTOR, ".modal-footer [data-modal-close]"
    ).click()
    wait.until(ec.invisibility_of_element_located(modal_locator))

    driver.find_element(By.CSS_SELECTOR, "#content summary").click()
    Select(driver.find_element(By.NAME, "phase")).select_by_value("2")
    driver.find_element(By.NAME, "review_id").send_keys(str(bulk.review_id))
    driver.find_element(*apply_filters).click()
    wait.until(
        ec.text_to_be_present_in_element(result_count, "Showing 1 of 1")
    )
    bulk_link = driver.find_element(By.CSS_SELECTOR, "#content tbody th a")
    assert bulk_link.get_attribute("href") == live_server.url + reverse(
        "phase2_bulk_workflow_status", args=[bulk.review_id, bulk.pk]
    )
    assert save_screenshot(
        driver, "bulk-workflow-monitoring-filtered"
    ).is_file()

    bulk_link.click()
    modal = wait.until(ec.visibility_of_element_located(modal_locator))
    assert "Example review citation" in modal.text
    assert save_screenshot(driver, "bulk-workflow-monitoring-modal").is_file()
    modal.find_element(By.LINK_TEXT, child.citation.display_title).click()
    detail_url = reverse(
        "l2_citation_detail",
        args=[bulk.review_id, child.citation_id],
        query={"workflow": child.pk},
    )
    wait.until(ec.url_to_be(live_server.url + detail_url))
    workflow_link = driver.find_element(
        By.LINK_TEXT, "Citation workflow details"
    )
    assert workflow_link.get_attribute("href") == live_server.url + reverse(
        "phase2_citation_workflow_status", args=[bulk.review_id, child.pk]
    )
    driver.get(live_server.url + reverse("task_list"))
    driver.find_element(By.LINK_TEXT, "Phase 2 citation workflows").click()
    assert driver.find_element(By.ID, "result-count").text == "Showing 2 of 2"
    assert save_screenshot(driver, "citation-workflow-monitoring").is_file()

    driver.find_element(By.CSS_SELECTOR, "#content summary").click()
    driver.find_element(By.NAME, "bulk_request_id").send_keys(str(bulk.pk))
    driver.find_element(By.NAME, "citation__title__icontains").send_keys(
        "Example"
    )
    Select(
        driver.find_element(By.NAME, "should_download_pdf")
    ).select_by_value("false")
    driver.find_element(*apply_filters).click()
    wait.until(
        ec.text_to_be_present_in_element(result_count, "Showing 1 of 1")
    )
    row = driver.find_element(By.CSS_SELECTOR, "#content tbody tr")
    assert "PDF processing failed." in row.text
    links = {
        link.get_attribute("href")
        for link in row.find_elements(By.TAG_NAME, "a")
    }
    for path in (
        reverse(
            "phase2_citation_workflow_status", args=[bulk.review_id, child.pk]
        ),
        reverse("citation_detail", args=[bulk.review_id, child.citation_id]),
        reverse("review_detail", args=[bulk.review_id]),
    ):
        assert live_server.url + path in links
    assert save_screenshot(
        driver, "citation-workflow-monitoring-filtered"
    ).is_file()
