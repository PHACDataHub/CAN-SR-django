import re
from datetime import datetime, timezone
from unittest.mock import patch

from django.urls import reverse

import pytest
from playwright.sync_api import expect

from my_app.tables.table_framework import TableDef
from tests.detail_modal_cases import create_answer_case


@pytest.mark.parametrize("stage", ["l1", "l2"])
def test_answer_to_citation_nested_modal(
    page, admin_user, force_login, save_screenshot, stage
):
    with patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 1, 15, 15, 30, tzinfo=timezone.utc),
    ):
        data = create_answer_case(stage, "agreement")
        force_login(admin_user)
        prefix = TableDef.COL_SELECTION_FORM_PREFIX
        table_url = reverse(f"{stage}_ai_answer_table", args=[data.review.pk])
        page.goto(
            f"{table_url}?{prefix}-submitted=True&{prefix}-columns=question"
        )
        url = reverse(
            f"{stage}_answer_detail_modal",
            args=[data.citation.pk, data.question.pk],
        )
        page.locator(f'button[hx-get="{url}"]').click()
        parent = page.locator(
            f"#{stage}-answer-details-{data.citation.pk}-{data.question.pk}"
        )
        expect(parent).to_have_class(re.compile(r"\bmodal-xl\b"))
        trigger = parent.locator("button[hx-get]")
        trigger.click()

        child = page.locator(f"#citation-details-{data.citation.pk}")
        expect(child).to_be_visible()
        expect(child).to_have_class(re.compile(r"\bmodal-lg\b"))
        expect(parent).to_be_visible()
        assert (
            child.locator(":scope > .modal-dialog").bounding_box()["width"]
            < parent.locator(":scope > .modal-dialog").bounding_box()["width"]
        )
        expect(child.locator("button[hx-get]")).to_have_count(0)
        expect(
            child.locator(f'details[data-detail-stage="{stage}"][open]')
        ).to_be_visible()
        save_screenshot("child-modal")
        child.locator(".modal-body").evaluate(
            "(body) => body.scrollTop = body.scrollHeight"
        )
        save_screenshot("child-modal-bottom")

        child.locator(".modal-footer button").click()
        expect(child).to_be_hidden()
        expect(trigger).to_be_focused()
        expect(parent).to_be_visible()
        page.keyboard.press("Escape")
        expect(parent).to_be_hidden()
