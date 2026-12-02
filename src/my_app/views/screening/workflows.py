from itertools import groupby

from django import forms
from django.db.models import Count
from django.http import HttpResponseRedirect
from django.tasks import TaskResultStatus
from django.views.generic import DetailView, FormView

import htpy as h

from proj.util import MissingPreconditionError

from my_app.models import (
    BulkWorkflowRequest,
    Phase2CitationWorkflowRequest,
    Phase2TaskLink,
    ScreeningStep,
)
from my_app.router import route
from my_app.services.bulk_workflow import (
    MAX_BULK_CITATIONS,
    QueueBulkResultsService,
    parameter_status,
    screening_status,
)
from my_app.views.view_utils import MustAccessReviewMixin
from shortcuts import (
    BasePageTemplate,
    GenericForm,
    HtpyTemplateMixin,
    StandardFormMixin,
)
from shortcuts import breadcrumbs as bc
from shortcuts import reverse, tdt


class BulkWorkflowForm(StandardFormMixin, forms.Form):
    start = forms.IntegerField(
        label=tdt("Start position"),
        min_value=1,
        max_value=2**63 - 1,
        initial=1,
        required=False,
    )
    end = forms.IntegerField(
        label=tdt("End position"),
        min_value=1,
        max_value=2**63 - 1,
        initial=MAX_BULK_CITATIONS,
        required=False,
    )


class WorkflowTemplate(BasePageTemplate):
    def content(self):
        phase = BulkWorkflowRequest.Phase(self.context["phase"])
        form = self.context["form"]
        errors = None
        if form.non_field_errors():
            errors = h.div(".alert.alert-danger", role="alert")[
                h.ul[(h.li[error] for error in form.non_field_errors())]
            ]
        if phase == BulkWorkflowRequest.Phase.L1:
            description = tdt("Run L1 screening for citations in this review.")
            details = tdt(
                "Each question runs initial screening followed by critical screening. Previous L1 screening results are replaced."
            )
        elif phase == BulkWorkflowRequest.Phase.PARAMETERS:
            description = tdt(
                "Run parameter extraction for citations whose L2 overall status is included."
            )
            details = tdt(
                "Text and figure extraction must already be complete. One extraction runs per citation and parameter, without critical screening. Previous parameter results are replaced."
            )
        else:
            description = tdt(
                "Run phase 2 for citations whose L1 overall status is included."
            )
            details = tdt(
                "Processes run in order: download missing PDFs, process PDFs, then L2 screening. Existing PDF extraction results are reused. L2 screening replaces previous screening results."
            )
        citation = self.context.get("citation")
        range_help = None
        if citation is None:
            range_help = h.p[
                tdt(
                    "Positions start at 1 in the eligible citation list, sorted by ascending ID. Both endpoints are included. Choose up to {limit} citations. List filters do not affect the range."
                ).format(limit=MAX_BULK_CITATIONS)
            ]
        else:
            description = citation.display_title
        title = tdt("{phase} workflow").format(phase=phase.label)
        return h.div(".container")[
            bc.BreadcrumbTrailForReview(self.context["review"])[
                bc.BreadcrumbItem(label=title)
            ],
            h.h1[title],
            h.p[description],
            range_help,
            h.p[details],
            h.form(method="post")[
                errors,
                GenericForm(form),
                h.button(".btn.btn-primary", type="submit")[
                    tdt("Start workflow")
                ],
            ],
        ]


class WorkflowLaunchView(MustAccessReviewMixin, HtpyTemplateMixin, FormView):
    form_class = BulkWorkflowForm
    template_component = WorkflowTemplate

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "phase": self.phase}

    def form_valid(self, form):
        try:
            workflow = self.queue(form.cleaned_data)
        except MissingPreconditionError as exc:
            form.add_error(None, str(exc))
            return self.form_invalid(form)
        return HttpResponseRedirect(self.status_url(workflow))


class BulkResultsWorkflowView(WorkflowLaunchView):
    def queue(self, options):
        return QueueBulkResultsService(
            self.review, self.phase, requested_by=self.request.user, **options
        ).perform()


@route("/reviews/<int:review_id>/phase-1/", name="phase1_bulk_workflow")
class BulkPhase1WorkflowView(BulkResultsWorkflowView):
    phase = BulkWorkflowRequest.Phase.L1

    def status_url(self, workflow):
        return reverse(
            "phase1_bulk_workflow_status", args=[self.review.pk, workflow.pk]
        )


@route("/reviews/<int:review_id>/phase-3/", name="phase3_bulk_workflow")
class BulkPhase3WorkflowView(BulkResultsWorkflowView):
    phase = BulkWorkflowRequest.Phase.PARAMETERS

    def status_url(self, workflow):
        return reverse(
            "phase3_bulk_workflow_status", args=[self.review.pk, workflow.pk]
        )


def WorkflowTaskCounts(workflow):
    if isinstance(workflow, Phase2CitationWorkflowRequest):
        links = workflow.task_links.all()
        step_labels = dict(Phase2TaskLink.Step.choices)
    elif workflow.phase == BulkWorkflowRequest.Phase.L1:
        links = workflow.phase1_task_links.all()
        step_labels = dict(ScreeningStep.choices)
    elif workflow.phase == BulkWorkflowRequest.Phase.L2:
        links = Phase2TaskLink.objects.filter(
            workflow_request__bulk_request=workflow
        )
        step_labels = dict(Phase2TaskLink.Step.choices)
    else:
        links = workflow.phase3_task_links.all()
        step_labels = {}

    fields = ["task__status"]
    if step_labels:
        fields.append("step")
    counts = list(
        links.values(*fields).annotate(total=Count("pk")).order_by(*fields)
    )
    if not counts:
        return None
    status_labels = dict(TaskResultStatus.choices)
    return h.table(".table")[
        h.caption[tdt("Background task links")],
        h.thead[
            h.tr[
                h.th(scope="col")[tdt("Step")],
                h.th(scope="col")[tdt("Task status")],
                h.th(scope="col")[tdt("Count")],
            ]
        ],
        h.tbody[
            [
                h.tr[
                    h.th(scope="row")[
                        step_labels.get(
                            count.get("step"), tdt("Parameter extraction")
                        )
                    ],
                    h.td[
                        status_labels.get(
                            count["task__status"], tdt("No linked task")
                        )
                    ],
                    h.td[str(count["total"])],
                ]
                for count in counts
            ]
        ],
    ]


class WorkflowStatusTemplate(BasePageTemplate):
    def members(self, workflow):
        if not isinstance(workflow, BulkWorkflowRequest):
            return []
        if workflow.phase == BulkWorkflowRequest.Phase.L2:
            return [
                h.li[
                    h.a(
                        href=reverse(
                            "phase2_citation_workflow_status",
                            args=[workflow.review_id, child.pk],
                        )
                    )[child.citation.display_title],
                    ": ",
                    child.get_status_display(),
                ]
                for child in workflow.citation_requests.select_related(
                    "citation"
                )
            ]
        if workflow.phase == BulkWorkflowRequest.Phase.L1:
            results = workflow.l1_results.select_related(
                "citation", "critical_result"
            )
        else:
            results = workflow.parameter_results.select_related("citation")
        members = []
        for citation_id, group in groupby(
            results.order_by("citation_id"),
            key=lambda result: result.citation_id,
        ):
            rows = list(group)
            if workflow.phase == BulkWorkflowRequest.Phase.L1:
                status = screening_status(rows)
                url = reverse(
                    "l1_citation_detail",
                    args=[workflow.review_id, citation_id],
                )
            else:
                status = parameter_status(rows)
                url = reverse(
                    "parameter_extraction_citation_detail",
                    args=[workflow.review_id, citation_id],
                )
            members.append(
                h.li[
                    h.a(href=url)[rows[0].citation.display_title],
                    ": ",
                    status.label,
                ]
            )
        return members

    def content(self):
        workflow = self.context["object"]
        phase = BulkWorkflowRequest.Phase.L2
        citation_title = None
        if isinstance(workflow, BulkWorkflowRequest):
            phase = BulkWorkflowRequest.Phase(workflow.phase)
        if workflow.citation_id:
            citation_title = h.p[workflow.citation.display_title]
        title = tdt("{phase} workflow status").format(phase=phase.label)
        return h.div(".container")[
            bc.BreadcrumbTrailForReview(self.context["review"])[
                bc.BreadcrumbItem(label=title)
            ],
            h.h1[title],
            citation_title,
            h.p[workflow.get_status_display()],
            h.p[workflow.error],
            h.p[tdt("Requested at"), ": ", str(workflow.requested_at)],
            h.p[tdt("Finished at"), ": ", str(workflow.finished_at or "")],
            h.ul[self.members(workflow)],
            WorkflowTaskCounts(workflow),
            h.a(".btn.btn-secondary", href=self.request.path)[
                tdt("Refresh status")
            ],
        ]


class BulkWorkflowStatusView(
    MustAccessReviewMixin, HtpyTemplateMixin, DetailView
):
    template_component = WorkflowStatusTemplate

    def get_queryset(self):
        return BulkWorkflowRequest.objects.filter(
            review=self.review, phase=self.phase
        )


@route(
    "/reviews/<int:review_id>/phase-1/requests/<int:pk>/",
    name="phase1_bulk_workflow_status",
)
class BulkPhase1WorkflowStatusView(BulkWorkflowStatusView):
    phase = BulkWorkflowRequest.Phase.L1


@route(
    "/reviews/<int:review_id>/phase-3/requests/<int:pk>/",
    name="phase3_bulk_workflow_status",
)
class BulkPhase3WorkflowStatusView(BulkWorkflowStatusView):
    phase = BulkWorkflowRequest.Phase.PARAMETERS
