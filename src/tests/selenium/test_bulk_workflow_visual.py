"""Capture bulk workflow pages without visual baseline comparisons."""

from django.tasks import TaskResultStatus
from django.urls import reverse

import pytest

from my_app.model_factories import CitationValidationFactory
from my_app.models import (
    BulkWorkflowRequest,
    L1CriticalScreeningResult,
    ScreeningActions,
)
from my_app.services.bulk_workflow import (
    QueueBulkResultsService,
    check_bulk_workflow_result,
    queue_single_citation_results,
)
from tests.bulk_workflow_cases import bulk_context
from tests.selenium.test_phase2_workflow_visual import capture_page, viewport


def launch_url(phase, review):
    if phase == 1:
        return reverse("phase1_bulk_workflow", args=[review.pk])
    if phase == 2:
        return reverse("phase2_bulk_workflow", args=[review.pk])
    return reverse("phase3_bulk_workflow", args=[review.pk])


def status_url(phase, review, bulk):
    if phase == 1:
        return reverse(
            "phase1_bulk_workflow_status", args=[review.pk, bulk.pk]
        )
    return reverse("phase3_bulk_workflow_status", args=[review.pk, bulk.pk])


@pytest.mark.parametrize(
    "phase,case",
    [
        (1, "ready"),
        (2, "ready"),
        (3, "ready"),
        (1, "unconfigured"),
        (3, "unconfigured"),
    ],
)
def test_bulk_launch_screenshots(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    viewport,
    phase,
    case,
):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    review, _, definition, _ = bulk_context(1 if phase == 2 else phase)
    if case == "unconfigured":
        definition.soft_delete()
    force_login(admin_user)
    driver.get(live_server.url + launch_url(phase, review))
    checkbox_name = "overwrite_existing"
    if phase == 2:
        checkbox_name = "overwrite_existing_l2"
        for name in (
            "should_download_pdf",
            "should_process_pdf",
            "should_run_l2",
        ):
            assert driver.find_element(By.NAME, name).is_selected()
    checkbox = driver.find_element(By.NAME, checkbox_name)
    assert not checkbox.is_selected()
    assert (
        "Deletes existing results. Useful if using a new LLM model or new questions"
        in checkbox.find_element(By.XPATH, "ancestor::label").text
    )
    if case == "unconfigured":
        driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()
        WebDriverWait(driver, 10).until(
            lambda browser: any(
                alert.is_displayed()
                for alert in browser.find_elements(
                    By.CSS_SELECTOR, ".alert-danger"
                )
            )
        )
    assert save_screenshot(
        driver, snapshot_name=f"phase{phase}-bulk-launch-{case}-{viewport}"
    ).is_file()


@pytest.mark.parametrize("phase", [1, 3])
@pytest.mark.parametrize(
    "case,expected",
    [
        ("pending", "pending"),
        ("completed", "completed"),
        ("completed-with-failures", "completed"),
        ("single-citation-failed", "failed"),
    ],
)
def test_bulk_status_screenshots(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    viewport,
    phase,
    case,
    expected,
):
    review, citations, question, _ = bulk_context(phase)
    for index, citation in enumerate(citations, start=1):
        citation.title = f"Study {index}: Community-based respiratory health interventions across urban and rural populations"
        citation.save()
    if case == "single-citation-failed":
        bulk = queue_single_citation_results(
            citations[0], review, phase, [question], requested_by=admin_user
        )
    else:
        bulk = QueueBulkResultsService(
            review, phase, requested_by=admin_user
        ).perform()
    if case != "pending":
        results = bulk.l1_results if phase == 1 else bulk.parameter_results
        links = (
            bulk.phase1_task_links if phase == 1 else bulk.phase3_task_links
        )
        for index, result in enumerate(results.order_by("citation_id")):
            result.status = "completed"
            task_status = TaskResultStatus.SUCCESSFUL
            if index == 0 and case != "completed":
                result.status = "abandoned"
                task_status = TaskResultStatus.FAILED
            result.save(update_fields=["status"])
            task = links.get(citation=result.citation, task__isnull=False).task
            task.status = task_status
            task.save(update_fields=["status"])
            if phase == 1 and result.status == "completed":
                L1CriticalScreeningResult.objects.create(
                    initial_result=result, status="completed"
                )
    check_bulk_workflow_result(bulk.pk)
    bulk.refresh_from_db()
    assert bulk.status == expected
    force_login(admin_user)
    capture_page(
        driver,
        live_server,
        save_screenshot,
        status_url(phase, review, bulk),
        f"phase{phase}-bulk-status-{case}-{viewport}",
        modal=True,
    )


@pytest.mark.parametrize("phase", [1, 2, 3])
def test_bulk_custom_range_screenshots(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    viewport,
    phase,
):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as ec
    from selenium.webdriver.support.ui import WebDriverWait

    context_phase = 1 if phase == 2 else phase
    citation_count = 3
    if phase == 1:
        citation_count = 11
    review, citations, question, _ = bulk_context(
        context_phase, count=citation_count
    )
    if phase == 2:
        for citation in citations:
            CitationValidationFactory(citation=citation)

    force_login(admin_user)
    url = live_server.url + launch_url(phase, review)
    driver.get(url)
    wait = WebDriverWait(driver, 10)
    start = driver.find_element(By.NAME, "start")
    end = driver.find_element(By.NAME, "end")
    assert start.get_attribute("value") == "1"
    assert end.get_attribute("value") == "100"

    start.clear()
    start.send_keys("2")
    end.clear()
    end.send_keys("3")
    if phase == 2:
        driver.find_element(By.NAME, "should_process_pdf").click()
        driver.find_element(By.NAME, "should_run_l2").click()
    submit_locator = (By.CSS_SELECTOR, "button[type='submit']")
    assert save_screenshot(
        driver, snapshot_name=f"phase{phase}-bulk-custom-range-{viewport}"
    ).is_file()
    end.clear()
    end.send_keys("102")
    driver.find_element(*submit_locator).click()
    alert = wait.until(
        ec.visibility_of_element_located((By.CSS_SELECTOR, ".alert-danger"))
    )
    assert "Choose a range of at most 100 citations." in alert.text
    assert not BulkWorkflowRequest.objects.filter(review=review).exists()
    assert driver.find_element(By.NAME, "start").get_attribute("value") == "2"
    assert save_screenshot(
        driver, snapshot_name=f"phase{phase}-bulk-range-too-large-{viewport}"
    ).is_file()

    assert driver.find_element(By.NAME, "end").get_attribute("value") == "102"
    end = driver.find_element(By.NAME, "end")
    end.clear()
    end.send_keys("3")
    driver.find_element(*submit_locator).click()
    wait.until(ec.url_changes(url))
    modal_locator = (By.ID, "bulk-workflow-status-modal")
    modal = wait.until(ec.visibility_of_element_located(modal_locator))

    list_routes = {
        1: "l1_citations_list",
        2: "l2_citations_list",
        3: "parameter_extraction_citations_list",
    }
    list_url = live_server.url + reverse(list_routes[phase], args=[review.pk])
    wait.until(ec.url_to_be(list_url))
    assert save_screenshot(
        driver,
        snapshot_name=f"phase{phase}-bulk-launched-from-list-{viewport}",
    ).is_file()
    modal.find_element(By.CSS_SELECTOR, "button[data-modal-close]").click()
    wait.until(ec.invisibility_of_element_located(modal_locator))
    driver.find_element(By.ID, "refresh-button").click()
    wait.until(ec.url_to_be(f"{list_url}?page=1"))
    page_url = f"{list_url}?page=1"
    if phase == 1:
        driver.find_element(
            By.XPATH, "//button[normalize-space()='Next']"
        ).click()
        page_url = f"{list_url}?page=2"
        wait.until(ec.url_to_be(page_url))

    driver.refresh()
    assert driver.current_url == page_url
    assert not driver.find_elements(By.ID, "bulk-workflow-status-modal")
    assert not driver.find_elements(
        By.CSS_SELECTOR, "[data-open-bulk-workflow]"
    )

    bulk = BulkWorkflowRequest.objects.get(review=review, phase=phase)
    if phase == 1:
        results = bulk.l1_results
    elif phase == 2:
        results = bulk.citation_requests
    else:
        results = bulk.parameter_results
    assert set(results.values_list("citation_id", flat=True)) == {
        citation.pk for citation in citations[1:3]
    }


@pytest.mark.parametrize(
    "phase,list_route,step",
    [
        (1, "l1_citations_list", "Initial screening"),
        (2, "l2_citations_list", "PDF download"),
        (3, "parameter_extraction_citations_list", "Parameter extraction"),
    ],
)
def test_screening_list_opens_and_refreshes_recent_workflow(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    settings,
    phase,
    list_route,
    step,
):
    from datetime import timedelta

    from django.utils import timezone

    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as ec
    from selenium.webdriver.support.ui import WebDriverWait

    from my_app.model_factories import BulkWorkflowRequestFactory
    from my_app.services.phase2_workflow import (
        QueueBulkWorkflowService,
        check_citation_workflow_result,
    )
    from my_app.views.screening.workflows import bulk_workflow_status_url

    settings.ENABLE_HTMX_POLLING = False
    review, citations, question, option = bulk_context(
        1 if phase == 2 else phase
    )
    if phase == 2:
        option.screening_action = ScreeningActions.ScreenIn
        option.save(update_fields=["screening_action"])
        citation = citations[0]
        citation.doi = "10.1234/example"
        citation.save(update_fields=["doi"])
        CitationValidationFactory(citation=citation)
        bulk = QueueBulkWorkflowService(
            review,
            requested_by=admin_user,
            should_process_pdf=False,
            should_run_l2=False,
        ).perform()
        child = bulk.citation_requests.get()
        check_citation_workflow_result(child.pk)
        link = child.task_links.get()
    else:
        bulk = QueueBulkResultsService(
            review, phase, requested_by=admin_user
        ).perform()
        if phase == 1:
            link = bulk.phase1_task_links.filter(task__isnull=False).first()
        else:
            link = bulk.phase3_task_links.first()
    old = BulkWorkflowRequestFactory(
        review=review, phase=phase, status="completed"
    )
    BulkWorkflowRequest.objects.filter(pk=old.pk).update(
        requested_at=timezone.now() - timedelta(hours=13)
    )

    force_login(admin_user)
    url = live_server.url + reverse(list_route, args=[review.pk])
    driver.get(url)
    links = driver.find_elements(By.CSS_SELECTOR, "a[hx-target='#modal-slot']")
    assert live_server.url + bulk_workflow_status_url(old) not in {
        element.get_attribute("href") for element in links
    }
    driver.find_element(
        By.CSS_SELECTOR, f'a[href="{bulk_workflow_status_url(bulk)}"]'
    ).click()

    wait = WebDriverWait(driver, 10)
    modal_locator = (By.ID, "bulk-workflow-status-modal")
    modal = wait.until(ec.visibility_of_element_located(modal_locator))
    table = (By.CSS_SELECTOR, "#bulk-workflow-status-content table")
    ready_row = f"{step} {TaskResultStatus.READY.label}"
    assert ready_row in modal.find_element(*table).text.replace("\n", " ")
    if phase == 1:
        assert "Critical screening No linked task" in modal.find_element(
            *table
        ).text.replace("\n", " ")
    assert driver.current_url == url
    assert save_screenshot(
        driver, f"phase{phase}-screening-workflow-modal"
    ).is_file()

    task = link.task
    task.status = TaskResultStatus.SUCCESSFUL
    task.save(update_fields=["status"])
    modal.find_element(
        By.XPATH, ".//button[normalize-space()='Refresh status']"
    ).click()
    wait.until(
        ec.text_to_be_present_in_element(
            table, str(TaskResultStatus.SUCCESSFUL.label)
        )
    )
    assert driver.find_element(*modal_locator) == modal
    assert save_screenshot(
        driver, f"phase{phase}-screening-workflow-modal-refreshed"
    ).is_file()
    modal.find_element(
        By.CSS_SELECTOR, ".modal-footer [data-modal-close]"
    ).click()
    wait.until(ec.invisibility_of_element_located(modal_locator))
    assert driver.current_url == url
