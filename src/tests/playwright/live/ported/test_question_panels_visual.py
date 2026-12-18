from datetime import datetime, timezone
from unittest.mock import patch

from django.urls import reverse

import pytest
from playwright.sync_api import expect

from my_app.models import (
    L1ScreeningResult,
    L2ScreeningResult,
    ParameterExtractionResult,
    ScreeningActions,
)
from tests.detail_modal_cases import panel_case
from tests.playwright.browser_actions import By
from tests.playwright.browser_actions import Conditions as ec
from tests.playwright.browser_actions import (
    Error as StaleElementReferenceException,
)
from tests.playwright.browser_actions import (
    Keys,
    Select,
    WebDriverWait,
    scroll_into_view,
)

PAGE_ROUTES = {
    "l1": "l1_citation_detail",
    "l2": "l2_citation_detail",
    "parameters": "parameter_extraction_citation_detail",
}


@pytest.fixture(autouse=True)
def fixed_time(settings, driver, live_server):
    settings.ENABLE_HTMX_POLLING = False
    with patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 1, 15, 15, 30, tzinfo=timezone.utc),
    ):
        yield
        driver.get(live_server.url + "/health/live")


def open_page(driver, live_server, data, stage):
    driver.set_window_size(1280, 800)
    driver.get(
        live_server.url
        + reverse(PAGE_ROUTES[stage], args=[data.review.pk, data.citation.pk])
    )
    return driver.find_element(
        By.ID, f"{stage}-question-panel-{data.citation.pk}-{data.question.pk}"
    )


@pytest.mark.parametrize("stage", ["l1", "l2", "parameters"])
@pytest.mark.parametrize(
    "case",
    ["neither", "human-only", "agreement", "disagreement", "pending", "error"],
)
def test_question_panel_visual(
    live_server, driver, admin_user, force_login, save_screenshot, stage, case
):
    data = panel_case(stage, case)
    force_login(admin_user)
    panel = open_page(driver, live_server, data, stage)
    details = panel.find_element(By.CSS_SELECTOR, ":scope > details")
    assert bool(details.get_attribute("open")) == (case == "error")
    assert (
        len(
            panel.find_elements(By.CSS_SELECTOR, 'button[hx-get*="/details/"]')
        )
        == 1
    )
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'start', behavior: 'instant'});",
        panel,
    )
    snapshot_element = panel
    if panel.rect["height"] > 720:
        snapshot_element = panel.find_element(
            By.CSS_SELECTOR, ".question-summary"
        )
    assert save_screenshot(
        driver,
        snapshot_name=f"{stage}-question-panel-{case}",
        element=snapshot_element,
    ).is_file()
    if case != "error":
        summary = details.find_element(By.CSS_SELECTOR, "summary")
        scroll_into_view(driver, summary)
        summary.click()
    if case in {"disagreement", "error"}:
        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'end', behavior: 'instant'});",
            details,
        )
        snapshot_element = None
        if details.rect["height"] <= 720:
            snapshot_element = details
        assert save_screenshot(
            driver,
            snapshot_name=f"{stage}-question-panel-{case}-more",
            element=snapshot_element,
        ).is_file()
    if case == "human-only":
        assert panel.find_element(By.CSS_SELECTOR, ".badge").text == "Human"
    button = panel.find_element(By.CSS_SELECTOR, 'button[hx-get*="/details/"]')
    scroll_into_view(driver, button)
    button.click()
    modal = WebDriverWait(driver, 10).until(
        lambda browser: browser.find_element(
            By.CSS_SELECTOR, ".citation-detail-modal.modal-visible"
        )
    )
    assert data.question.title in modal.text
    modal.find_element(By.CSS_SELECTOR, ".modal-footer button").click()
    WebDriverWait(driver, 10).until(
        lambda browser: browser.switch_to.active_element == button
    )


@pytest.mark.parametrize("stage", ["l1", "l2", "parameters"])
@pytest.mark.parametrize("with_ai", [False, True])
def test_enter_human_answer_before_ai(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    stage,
    with_ai,
):
    case = "neither"
    if with_ai:
        case = "ai-only"
    data = panel_case(stage, case)
    suffix = "before-ai"
    if with_ai:
        suffix = "ai-disagreement"
    force_login(admin_user)
    panel = open_page(driver, live_server, data, stage)
    if with_ai and stage != "parameters":
        driver.find_element(
            By.CSS_SELECTOR, '#citation-validation [value="out"]'
        ).click()
        WebDriverWait(driver, 10).until(
            ec.text_to_be_present_in_element(
                (By.ID, "citation-validation"), "Human disagrees"
            )
        )
    summary = panel.find_element(By.CSS_SELECTOR, "details > summary")
    scroll_into_view(driver, summary)
    summary.click()
    button = panel.find_element(
        By.CSS_SELECTOR, 'button[hx-get*="/human-answer/"]'
    )
    scroll_into_view(driver, button)
    if stage != "parameters" and with_ai:
        assert save_screenshot(
            driver, snapshot_name=f"{stage}-enter-human-answer"
        ).is_file()
    button.click()
    modal = WebDriverWait(driver, 10).until(
        lambda browser: browser.find_element(
            By.CSS_SELECTOR, "[data-modal].modal-visible"
        )
    )
    if stage == "parameters":
        modal.find_element(
            By.CSS_SELECTOR, 'input[name="found"][value="True"]'
        ).click()
        value = "Community clinics"
        if with_ai:
            value = "Schools"
        modal.find_element(By.NAME, "value").send_keys(value)
    else:
        option = data.question.options.first()
        if with_ai:
            option = data.question.options.last()
        Select(modal.find_element(By.NAME, "selected_option")).select_by_value(
            str(option.pk)
        )
    modal.find_element(By.NAME, "notes").send_keys("Reviewed without AI")
    assert save_screenshot(
        driver, snapshot_name=f"{stage}-manual-answer-form-{suffix}"
    ).is_file()
    page = driver.page
    validation = page.locator("#citation-validation")
    if with_ai and stage != "parameters":
        previous_validation = validation.element_handle()
    modal.find_element(By.CSS_SELECTOR, 'button[type="submit"]').click()
    panel_id = f"{stage}-question-panel-{data.citation.pk}-{data.question.pk}"
    WebDriverWait(driver, 10).until(
        lambda browser: browser.find_element(By.ID, panel_id)
        .find_element(By.CSS_SELECTOR, ".badge")
        .text
        == "Human"
    )
    WebDriverWait(driver, 10).until(
        lambda browser: not browser.find_elements(
            By.CSS_SELECTOR, "[data-modal].modal-visible"
        )
    )
    if with_ai and stage != "parameters":
        # Saving the answer triggers a separate HTMX request for this panel.
        page.wait_for_function(
            """
            (previous) => {
                const current = document.getElementById(previous.id);
                return !previous.isConnected && current
                    && !current.classList.contains('htmx-settling');
            }
            """,
            arg=previous_validation,
            timeout=10000,
        )
        expect(validation).to_contain_text("Human disagrees")
        assert save_screenshot(
            driver,
            snapshot_name=f"{stage}-disagreement-with-human-answer",
            element=validation,
        ).is_file()
    panel = driver.find_element(By.ID, panel_id)
    edit_button = panel.find_element(
        By.CSS_SELECTOR, 'button[hx-get*="/human-answer/"]'
    )
    scroll_into_view(driver, edit_button)
    expected_label = (
        "Modify human answer" if stage != "parameters" else "Edit answer"
    )
    assert expected_label in edit_button.text
    if stage != "parameters" and with_ai:
        assert save_screenshot(
            driver,
            snapshot_name=f"{stage}-modify-human-answer",
        ).is_file()
    result_model = {
        "l1": L1ScreeningResult,
        "l2": L2ScreeningResult,
        "parameters": ParameterExtractionResult,
    }[stage]
    assert (
        result_model.objects.filter(citation=data.citation).exists() == with_ai
    )
    assert panel.find_element(
        By.CSS_SELECTOR, ":scope > details"
    ).get_attribute("open")
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
        panel,
    )
    assert save_screenshot(
        driver, snapshot_name=f"{stage}-manual-answer-saved-{suffix}"
    ).is_file()


@pytest.mark.parametrize("decision", ["in", "out"])
@pytest.mark.parametrize("baseline", ["manual", "ai-in", "ai-out"])
@pytest.mark.parametrize("stage", ["l1", "l2"])
def test_citation_validation(
    live_server,
    driver,
    admin_user,
    force_login,
    save_screenshot,
    stage,
    baseline,
    decision,
):
    data = panel_case(stage, "error" if baseline == "manual" else "ai-only")
    if baseline == "ai-out":
        data.result.selected_option = data.question.options.get(
            screening_action=ScreeningActions.ScreenOut
        )
        data.result.save(update_fields=["selected_option"])
    force_login(admin_user)
    panel = open_page(driver, live_server, data, stage)
    assert panel.find_element(
        By.CSS_SELECTOR, 'details button[hx-get*="/human-answer/"]'
    )
    wait = WebDriverWait(
        driver, 10, ignored_exceptions=(StaleElementReferenceException,)
    )
    summary = (By.ID, f"{panel.get_attribute('id')}-summary")
    if baseline == "manual":
        assert "Needs human review" in driver.find_element(*summary).text
    locator = (By.ID, "citation-validation")
    control = driver.find_element(*locator)
    expected = {
        "manual": "AI screening decision: Needs human review",
        "ai-in": "AI screening decision: Screen in",
        "ai-out": "AI screening decision: Screen out",
    }
    assert expected[baseline] in control.text
    assert ("Was AI correct?" in control.text) == (baseline != "manual")
    if decision == "in":
        assert save_screenshot(
            driver,
            snapshot_name=f"{stage}-{baseline}-screening-options",
            element=control,
        ).is_file()

    control.find_element(
        By.CSS_SELECTOR, f'button[value="{decision}"]'
    ).click()
    human_line = f"Human screening decision: Screen {decision}"
    wait.until(ec.text_to_be_present_in_element(locator, human_line))
    wait.until(ec.text_to_be_present_in_element(summary, "Completed"))
    decision_focus = "citation-validation-ai-decision"
    if baseline == "manual":
        decision_focus = "citation-validation-human-decision"
    wait.until(
        lambda browser: browser.switch_to.active_element.get_attribute("id")
        == decision_focus
    )
    control = driver.find_element(*locator)
    agrees = baseline == f"ai-{decision}"
    disagrees = baseline != "manual" and not agrees
    assert ("Human agrees" in control.text) == agrees
    assert ("Human disagrees" in control.text) == disagrees
    assert bool(control.find_elements(By.TAG_NAME, "s")) == disagrees
    assert "Notes:" not in control.text
    if baseline == "manual":
        assert "Needs human review" in control.text
    assert (
        driver.find_element(
            By.CSS_SELECTOR, "#citation-screening-progress [role=progressbar]"
        ).get_attribute("aria-valuenow")
        == "100"
    )
    snapshot = f"{stage}-{baseline}-human-{decision}-summary"
    assert save_screenshot(
        driver,
        snapshot_name=snapshot,
        element=control,
    ).is_file()

    edit_button = control.find_element(By.CSS_SELECTOR, "button[hx-get]")
    edit_button.click()
    modal_locator = (
        By.CSS_SELECTOR,
        "#edit-citation-validation.modal-visible",
    )
    modal = wait.until(ec.visibility_of_element_located(modal_locator))
    if stage == "l1" and baseline == "ai-in" and decision == "in":
        wait.until(
            lambda browser: browser.execute_script(
                "return arguments[0].contains(document.activeElement);", modal
            )
        )
        driver.switch_to.active_element.send_keys(Keys.ESCAPE)
        wait.until(ec.staleness_of(modal))
        assert driver.switch_to.active_element == edit_button
        edit_button.click()
        modal = wait.until(ec.visibility_of_element_located(modal_locator))
    notes = modal.find_element(By.NAME, "notes")
    notes.send_keys("Reviewed the eligibility criteria.")
    if stage == "l1" and baseline == "manual" and decision == "in":
        assert save_screenshot(
            driver,
            snapshot_name="l1-screening-decision-edit",
            element=modal.find_element(By.CSS_SELECTOR, ".modal-content"),
        ).is_file()
    modal.find_element(By.CSS_SELECTOR, 'button[type="submit"]').click()
    wait.until(ec.staleness_of(modal))
    wait.until(
        lambda browser: browser.switch_to.active_element.get_attribute("id")
        == decision_focus
    )
    assert (
        data.citation.validations.get(stage=stage).notes
        == "Reviewed the eligibility criteria."
    )

    wait.until(
        ec.text_to_be_present_in_element(
            locator, "Notes: Reviewed the eligibility criteria."
        )
    )
    assert save_screenshot(
        driver,
        snapshot_name=f"{snapshot}-with-notes",
        element=driver.find_element(*locator),
    ).is_file()

    driver.find_element(*locator).find_element(
        By.CSS_SELECTOR, "button[hx-get]"
    ).click()
    modal = wait.until(ec.visibility_of_element_located(modal_locator))
    decision_select = Select(modal.find_element(By.NAME, "decision"))
    decision_select.select_by_value("")
    modal.find_element(By.CSS_SELECTOR, 'button[type="submit"]').click()
    wait.until(ec.staleness_of(modal))
    wait.until(
        ec.presence_of_element_located(
            (By.CSS_SELECTOR, "#citation-validation button[value=in]")
        )
    )
    cleared_focus = "citation-validation-ai-decision"
    wait.until(
        lambda browser: browser.switch_to.active_element.get_attribute("id")
        == cleared_focus
    )
    assert driver.switch_to.active_element.get_attribute("tabindex") == "-1"
    assert data.citation.validations.get(stage=stage).decision is None
    if baseline == "manual":
        wait.until(
            ec.text_to_be_present_in_element(summary, "Needs human review")
        )
