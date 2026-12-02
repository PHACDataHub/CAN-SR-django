from django import forms
from django.db.models import F
from django.urls import reverse
from django.utils.functional import cached_property
from django.views.generic import ListView

import htpy as h

from proj.form_util import FormControlMixin, SelectMixin
from proj.text import tdt

from my_app.models import BulkWorkflowRequest, Phase2CitationWorkflowRequest
from my_app.models.workflow import WorkflowStatus
from my_app.router import route
from my_app.views.task_monitoring import (
    MonitoringListPage,
    WorkflowMonitoringLinks,
    format_timestamp,
)
from shortcuts import HtpyTemplateMixin, MustPassRuleMixin


def date_filter(label):
    return forms.DateTimeField(
        label=label,
        required=False,
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M:%S",
            attrs={"type": "datetime-local", "step": "1"},
        ),
    )


def id_filter(label):
    return forms.IntegerField(label=label, required=False, min_value=1)


def boolean_filter(label):
    return forms.NullBooleanField(
        label=label,
        required=False,
    )


class WorkflowFilterForm(FormControlMixin, SelectMixin, forms.Form):
    id = id_filter(tdt("Workflow ID"))
    status__in = forms.MultipleChoiceField(
        label=tdt("Status"),
        required=False,
        choices=WorkflowStatus.choices,
        help_text=tdt("Leave blank to show all statuses."),
    )
    requested_by__username__icontains = forms.CharField(
        label=tdt("Requester username"), required=False
    )
    requested_at__gte = date_filter(tdt("Created at or after"))
    requested_at__lte = date_filter(tdt("Created at or before"))
    finished_at__gte = date_filter(tdt("Finished at or after"))
    finished_at__lte = date_filter(tdt("Finished at or before"))
    error__icontains = forms.CharField(
        label=tdt("Error contains"), required=False
    )


class BulkWorkflowFilterForm(WorkflowFilterForm):
    phase = forms.TypedChoiceField(
        label=tdt("Phase"),
        required=False,
        choices=[("", tdt("All phases")), *BulkWorkflowRequest.Phase.choices],
        coerce=int,
    )
    review_id = id_filter(tdt("Review ID"))


class CitationWorkflowFilterForm(WorkflowFilterForm):
    bulk_request_id = id_filter(tdt("Parent bulk workflow ID"))
    bulk_request__isnull = forms.TypedChoiceField(
        label=tdt("Parent bulk workflow"),
        required=False,
        choices=[
            ("", tdt("Any")),
            ("yes", tdt("Standalone")),
            ("no", tdt("Part of a bulk workflow")),
        ],
        coerce=lambda value: value == "yes",
    )
    citation_id = id_filter(tdt("Citation ID"))
    citation__title__icontains = forms.CharField(
        label=tdt("Citation title contains"), required=False
    )
    citation__dataset__review_id = id_filter(tdt("Review ID"))
    should_download_pdf = boolean_filter(tdt("Download PDF"))
    should_process_pdf = boolean_filter(tdt("Process PDF"))
    should_run_l2 = boolean_filter(tdt("Run L2 screening"))
    current_process = forms.ChoiceField(
        label=tdt("Current process"),
        required=False,
        choices=[
            ("", tdt("All processes")),
            *Phase2CitationWorkflowRequest.Process.choices,
        ],
    )


def bulk_workflow_link(workflow):
    if workflow.phase == BulkWorkflowRequest.Phase.L1:
        url = reverse(
            "phase1_bulk_workflow_status",
            args=[workflow.review_id, workflow.pk],
        )
    elif workflow.phase == BulkWorkflowRequest.Phase.L2:
        url = reverse(
            "phase2_bulk_workflow_status",
            args=[workflow.review_id, workflow.pk],
        )
    else:
        url = reverse(
            "phase3_bulk_workflow_status",
            args=[workflow.review_id, workflow.pk],
        )
    return h.a(href=url)[str(workflow.pk)]


def review_link(review):
    return h.a(href=reverse("review_detail", args=[review.pk]))[str(review)]


def WorkflowTimestamp(value):
    if value is None:
        return "—"
    day, clock = format_timestamp(value).split(" ", 1)
    return h.time(datetime=value.isoformat())[
        h.span(".text-nowrap")[day], " ", h.span(".text-nowrap")[clock]
    ]


def yes_no(value):
    if value:
        return tdt("Yes")
    return tdt("No")


class WorkflowListPage(MonitoringListPage):
    empty_message = tdt("No workflows match these filters.")
    common_columns = {
        "id": tdt("ID"),
        "status": tdt("Status"),
        "requested_at": tdt("Created at"),
        "requested_by": tdt("Requested by"),
        "finished_at": tdt("Finished at"),
        "error": tdt("Error"),
    }

    def head_title(self):
        return self.title

    def introduction(self):
        return [
            h.p[h.a(href=reverse("task_list"))[tdt("Background tasks")]],
            WorkflowMonitoringLinks(),
        ]

    def filters(self):
        return h.details(
            ".mb-3", open=bool(self.context["filter_form"].errors)
        )[
            h.summary[tdt("Filters")],
            super().filters(),
        ]

    def headers(self):
        return [
            self.sort_header(field, label)
            for field, label in {
                **self.common_columns,
                **self.extra_columns,
            }.items()
        ]

    def table_row(self, workflow):
        return h.tr[
            h.th(scope="row")[self.id_link(workflow)],
            h.td[workflow.get_status_display()],
            h.td[WorkflowTimestamp(workflow.requested_at)],
            h.td[str(workflow.requested_by or "—")],
            h.td[WorkflowTimestamp(workflow.finished_at)],
            h.td(".workflow-error")[workflow.error or "—"],
            [h.td[value] for value in self.extra_cells(workflow)],
        ]


class BulkWorkflowListPage(WorkflowListPage):
    title = tdt("Bulk workflows")
    extra_columns = {
        "phase": tdt("Phase"),
        "review": tdt("Review"),
        "citation": tdt("Citation"),
    }
    id_link = staticmethod(bulk_workflow_link)

    def extra_cells(self, workflow):
        citation = "—"
        if workflow.citation_id:
            citation = workflow.citation.display_title
        return (
            workflow.get_phase_display(),
            review_link(workflow.review),
            citation,
        )


class CitationWorkflowListPage(WorkflowListPage):
    title = tdt("Phase 2 citation workflows")
    extra_columns = {
        "bulk_request": tdt("Parent bulk workflow"),
        "citation": tdt("Citation"),
        "citation__dataset__review": tdt("Review"),
        "should_download_pdf": tdt("Download PDF"),
        "should_process_pdf": tdt("Process PDF"),
        "should_run_l2": tdt("Run L2 screening"),
        "current_process": tdt("Current process"),
    }

    def id_link(self, workflow):
        url = reverse(
            "phase2_citation_workflow_status",
            args=[workflow.citation.dataset.review_id, workflow.pk],
        )
        return h.a(href=url)[str(workflow.pk)]

    def extra_cells(self, workflow):
        citation = workflow.citation
        review = citation.dataset.review
        parent = "—"
        if workflow.bulk_request_id:
            parent = bulk_workflow_link(workflow.bulk_request)
        return (
            parent,
            h.a(
                href=reverse("citation_detail", args=[review.pk, citation.pk])
            )[citation.display_title],
            review_link(review),
            yes_no(workflow.should_download_pdf),
            yes_no(workflow.should_process_pdf),
            yes_no(workflow.should_run_l2),
            workflow.get_current_process_display(),
        )


class WorkflowListView(MustPassRuleMixin, HtpyTemplateMixin, ListView):
    rule_name = "is_admin"
    paginate_by = 50

    @cached_property
    def filter_form(self):
        form = self.form_class(self.request.GET)
        form.is_valid()
        return form

    @cached_property
    def sort(self):
        sort = self.request.GET.get("sort", "-requested_at")
        field = sort.removeprefix("-")
        page = self.template_component
        if field in page.common_columns or field in page.extra_columns:
            return sort
        return "-requested_at"

    def get_queryset(self):
        filters = {
            field: value
            for field, value in self.filter_form.cleaned_data.items()
            if value not in (None, "", [])
        }
        field = F(self.sort.removeprefix("-"))
        if self.sort.startswith("-"):
            order = field.desc(nulls_last=True)
        else:
            order = field.asc(nulls_last=True)
        return super().get_queryset().filter(**filters).order_by(order, "pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            filter_form=self.filter_form, sort=self.sort, **kwargs
        )


@route("tasks/workflows/bulk/", name="bulk_workflow_list")
class BulkWorkflowListView(WorkflowListView):
    template_component = BulkWorkflowListPage
    form_class = BulkWorkflowFilterForm
    queryset = BulkWorkflowRequest.objects.select_related(
        "review", "requested_by", "citation"
    )


@route("tasks/workflows/phase-2-citations/", name="citation_workflow_list")
class CitationWorkflowListView(WorkflowListView):
    template_component = CitationWorkflowListPage
    form_class = CitationWorkflowFilterForm
    queryset = Phase2CitationWorkflowRequest.objects.select_related(
        "bulk_request", "citation__dataset__review", "requested_by"
    )
