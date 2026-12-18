from unittest.mock import patch

from django.urls import reverse

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from tests.my_app.test_screening_threshold_preview import (
    create_threshold_preview_review,
)


def test_threshold_preview_pagination(
    live_server, driver, admin_user, force_login, save_screenshot, settings
):
    settings.ENABLE_HTMX_POLLING = False
    review = create_threshold_preview_review()
    force_login(admin_user)
    path = reverse("l1_citations_list", args=[review.pk])
    driver.get(f"{live_server.url}{path}")
    driver.find_element(By.LINK_TEXT, "Workload reduction").send_keys(
        Keys.ENTER
    )

    with patch(
        "my_app.views.screening.threshold_preview.ThresholdPreviewView.paginate_by",
        2,
    ):
        driver.find_element(By.NAME, "confidence").clear()
        driver.find_element(By.NAME, "questions-1-confidence").clear()
        driver.find_element(
            By.XPATH, "//button[.='Preview thresholds']"
        ).send_keys(Keys.ENTER)

        results = (By.ID, "ambiguous-citations")
        wait = WebDriverWait(driver, 10)
        wait.until(EC.text_to_be_present_in_element(results, "Page 1 of 3"))
        driver.find_element(*results).find_element(
            By.LINK_TEXT, "Next"
        ).send_keys(Keys.ENTER)
        wait.until(EC.text_to_be_present_in_element(results, "Page 2 of 3"))
        assert (
            driver.switch_to.active_element.get_attribute("id") == results[1]
        )
        assert save_screenshot(
            driver, "threshold-preview-pagination"
        ).is_file()
