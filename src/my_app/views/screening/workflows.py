from datetime import timedelta
from itertools import groupby

from django import forms
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseRedirect
from django.tasks import TaskResultStatus
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.vary import vary_on_headers
from django.views.generic import DetailView, FormView

import htpy as h

from proj.htpy.modal_component import ModalComponent
from proj.text import tm
from proj.util import MissingPreconditionError
from proj.view_util import format_timestamp

from my_app.models import (
    BulkWorkflowRequest,
    Citation,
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
from my_app.views.screening.progress import (
    L1_PROGRESS,
    L2_PROGRESS,
    PARAMETER_PROGRESS,
    PhaseProgressSummary,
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


RERUN_RESULTS_HELP = tdt(
    "Deletes existing results. Useful if using a new LLM model or new questions"
)


class BulkResultsWorkflowForm(BulkWorkflowForm):
    overwrite_existing = forms.BooleanField(
        label=tdt("Re-run L1 screening for existing results"),
        help_text=RERUN_RESULTS_HELP,
        required=False,
        initial=False,
    )


class BulkParametersWorkflowForm(BulkResultsWorkflowForm):
    overwrite_existing = forms.BooleanField(
        label=tdt("Re-run parameter extraction for existing results"),
        help_text=RERUN_RESULTS_HELP,
        required=False,
        initial=False,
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
                "Each question runs initial screening followed by critical screening."
            )
        elif phase == BulkWorkflowRequest.Phase.PARAMETERS:
            description = tdt(
                "Run parameter extraction for citations whose L2 overall status is included."
            )
            details = tdt(
                "Text and figure extraction must already be complete. One extraction runs per citation and parameter, without critical screening."
            )
        else:
            description = tdt(
                "Run phase 2 for citations whose L1 overall status is included."
            )
            details = tdt(
                "Processes run in order: download missing PDFs, process PDFs, then L2 screening. Existing PDF extraction results are reused."
            )
        citation = self.context.get("citation")
        if citation is not None and phase == BulkWorkflowRequest.Phase.L2:
            details = tdt(
                "Processes run in order: download missing PDFs, process PDFs, then L2 screening. Existing PDF extraction results are reused. L2 screening replaces previous screening results."
            )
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


class BulkWorkflowLaunchView(WorkflowLaunchView):
    def status_url(self, workflow):
        return bulk_workflow_list_url(
            workflow, query={"open_workflow": workflow.pk}
        )


class BulkResultsWorkflowView(BulkWorkflowLaunchView):
    form_class = BulkResultsWorkflowForm

    def queue(self, options):
        return QueueBulkResultsService(
            self.review, self.phase, requested_by=self.request.user, **options
        ).perform()


@route("/reviews/<int:review_id>/phase-1/", name="phase1_bulk_workflow")
class BulkPhase1WorkflowView(BulkResultsWorkflowView):
    phase = BulkWorkflowRequest.Phase.L1


@route("/reviews/<int:review_id>/phase-3/", name="phase3_bulk_workflow")
class BulkPhase3WorkflowView(BulkResultsWorkflowView):
    form_class = BulkParametersWorkflowForm
    phase = BulkWorkflowRequest.Phase.PARAMETERS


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


def WorkflowStatusMembers(workflow, phase_statuses):
    if workflow.phase == BulkWorkflowRequest.Phase.L2:
        return [
            h.li[
                h.a(
                    href=reverse(
                        "l2_citation_detail",
                        args=[workflow.review_id, child.citation_id],
                        query={"workflow": child.pk},
                    )
                )[child.citation.display_title],
                ": ",
                child.get_status_display(),
                " - ",
                phase_statuses[child.citation_id],
            ]
            for child in workflow.citation_requests.filter(
                citation_id__in=phase_statuses
            ).select_related("citation")
        ]
    if workflow.phase == BulkWorkflowRequest.Phase.L1:
        results = workflow.l1_results.select_related(
            "citation", "critical_result"
        )
    else:
        results = workflow.parameter_results.select_related("citation")
    members = []
    for citation_id, group in groupby(
        results.filter(citation_id__in=phase_statuses).order_by("citation_id"),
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
                " - ",
                phase_statuses[citation_id],
            ]
        )
    return members


def bulk_workflow_status_url(workflow):
    args = [workflow.review_id, workflow.pk]
    if workflow.phase == BulkWorkflowRequest.Phase.L1:
        return reverse("phase1_bulk_workflow_status", args=args)
    if workflow.phase == BulkWorkflowRequest.Phase.L2:
        return reverse("phase2_bulk_workflow_status", args=args)
    return reverse("phase3_bulk_workflow_status", args=args)


def bulk_workflow_list_url(workflow, *, query=None):
    args = [workflow.review_id]
    if workflow.phase == BulkWorkflowRequest.Phase.L1:
        return reverse("l1_citations_list", args=args, query=query)
    if workflow.phase == BulkWorkflowRequest.Phase.L2:
        return reverse("l2_citations_list", args=args, query=query)
    return reverse(
        "parameter_extraction_citations_list", args=args, query=query
    )


def OpenBulkWorkflowStatus(request, review, phase):
    workflow_id = request.GET.get("open_workflow", "")
    if not (
        workflow_id.isascii()
        and workflow_id.isdecimal()
        and len(workflow_id) <= 19
    ):
        return None
    workflow = BulkWorkflowRequest.objects.filter(
        pk=int(workflow_id), review=review, phase=phase, citation__isnull=True
    ).first()
    if workflow is None:
        return None
    return h.div(
        hidden=True,
        hx_get=bulk_workflow_status_url(workflow),
        hx_trigger="load",
        hx_target="#modal-slot",
        hx_sync="this:drop",
        data_open_bulk_workflow=True,
    )


def BulkWorkflowStatusLink(workflow, label):
    url = bulk_workflow_status_url(workflow)
    return h.a(
        href=url,
        hx_get=url,
        hx_target="#modal-slot",
        hx_swap="innerHTML",
        hx_sync="this:drop",
        hx_disabled_elt="this",
    )[label]


def RecentBulkWorkflows(review, phase):
    workflows = list(
        BulkWorkflowRequest.objects.filter(
            review=review,
            phase=phase,
            citation__isnull=True,
            requested_at__gt=timezone.now() - timedelta(hours=12),
        ).order_by("-requested_at", "-pk")
    )
    if not workflows:
        return None
    return h.section(".mb-3")[
        h.h2(".h5")[tdt("Recent bulk workflows")],
        h.ul[
            [
                h.li[
                    BulkWorkflowStatusLink(
                        workflow,
                        format_timestamp(workflow.requested_at),
                    ),
                    " · ",
                    workflow.get_status_display(),
                ]
                for workflow in workflows
            ]
        ],
    ]


def WorkflowStatusTitle(workflow):
    phase = BulkWorkflowRequest.Phase.L2
    if isinstance(workflow, BulkWorkflowRequest):
        phase = BulkWorkflowRequest.Phase(workflow.phase)
    return tdt("{phase} workflow status").format(phase=phase.label)


def bulk_workflow_citation_progress(workflow):
    citations = Citation.objects.filter(dataset__review_id=workflow.review_id)
    member = Q(pk=workflow.citation_id)
    if workflow.phase == BulkWorkflowRequest.Phase.L1:
        member |= Q(pk__in=workflow.l1_results.values("citation_id"))
        member |= Q(pk__in=workflow.phase1_task_links.values("citation_id"))
        return citations.filter(member).add_l1_progress(), L1_PROGRESS
    if workflow.phase == BulkWorkflowRequest.Phase.L2:
        member |= Q(pk__in=workflow.citation_requests.values("citation_id"))
        return citations.filter(member).add_l2_progress(), L2_PROGRESS
    member |= Q(pk__in=workflow.parameter_results.values("citation_id"))
    member |= Q(pk__in=workflow.phase3_task_links.values("citation_id"))
    return (
        citations.filter(member).add_parameter_progress(),
        PARAMETER_PROGRESS,
    )


def WorkflowStatusContent(workflow):
    citation_title = None
    if workflow.citation_id:
        citation_title = h.p[workflow.citation.display_title]
    phase_progress = None
    members = []
    if isinstance(workflow, BulkWorkflowRequest):
        citations, labels = bulk_workflow_citation_progress(workflow)
        phase_progress = PhaseProgressSummary(citations, labels)
        phase_statuses = {
            citation_id: labels[step]
            for citation_id, step in citations.order_by().values_list(
                "pk", "phase_progress"
            )
        }
        members = WorkflowStatusMembers(workflow, phase_statuses)
    return h.fragment[
        citation_title,
        h.p[workflow.get_status_display()],
        h.p[workflow.error] if workflow.error else None,
        h.p[
            tdt("Requested at"), ": ", format_timestamp(workflow.requested_at)
        ],
        h.p[tdt("Finished at"), ": ", format_timestamp(workflow.finished_at)],
        phase_progress,
        h.ul[members],
        WorkflowTaskCounts(workflow),
    ]


class WorkflowStatusTemplate(BasePageTemplate):
    def content(self):
        workflow = self.context["object"]
        title = WorkflowStatusTitle(workflow)
        return h.div(".container")[
            bc.BreadcrumbTrailForReview(self.context["review"])[
                bc.BreadcrumbItem(label=title)
            ],
            h.h1[title],
            WorkflowStatusContent(workflow),
            h.a(".btn.btn-secondary", href=self.request.path)[
                tdt("Refresh status")
            ],
        ]


class BulkWorkflowStatusShell(BasePageTemplate):
    def head_title(self):
        return WorkflowStatusTitle(self.context["object"])

    def content(self):
        workflow = self.context["object"]
        url = bulk_workflow_status_url(workflow)
        list_url = bulk_workflow_list_url(workflow)
        return h.div(".container")[
            h.a(href=list_url)[tdt("Back to citations")],
            h.button(
                ".btn.btn-primary.ms-2",
                type="button",
                hx_get=url,
                hx_trigger="load, click",
                hx_target="#modal-slot",
            )[tdt("View workflow status")],
        ]


def BulkWorkflowStatusModal(workflow):
    title = WorkflowStatusTitle(workflow)
    return ModalComponent(
        modal_id="bulk-workflow-status-modal",
        aria_labelledby="bulk-workflow-status-title",
        header=h.fragment[
            h.h1("#bulk-workflow-status-title.modal-title.fs-5")[title],
            h.button(
                ".btn-close",
                type="button",
                data_modal_close=True,
                aria_label=str(tm("close")),
            ),
        ],
        footer=h.fragment[
            h.button(
                ".btn.btn-primary",
                type="button",
                hx_get=bulk_workflow_status_url(workflow),
                hx_target="#bulk-workflow-status-content",
                hx_select="#bulk-workflow-status-content",
                hx_swap="outerHTML",
                hx_disabled_elt="this",
            )[tdt("Refresh status")],
            h.button(
                ".btn.btn-secondary", type="button", data_modal_close=True
            )[tm("close")],
        ],
    )[
        h.div(aria_live="polite")[
            h.div("#bulk-workflow-status-content")[
                WorkflowStatusContent(workflow)
            ]
        ]
    ]


@method_decorator(vary_on_headers("HX-Request"), name="dispatch")
class BulkWorkflowStatusView(
    MustAccessReviewMixin, HtpyTemplateMixin, DetailView
):
    template_component = BulkWorkflowStatusShell

    def render_to_response(self, context, **response_kwargs):
        if self.request.htmx:
            return HttpResponse(str(BulkWorkflowStatusModal(self.object)))
        return super().render_to_response(context, **response_kwargs)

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
