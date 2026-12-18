from django import forms
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.middleware.csrf import get_token
from django.utils import formats, timezone
from django.views import View

import htpy as h

from proj.htpy.modal_component import ModalComponent

from my_app.models import (
    AIValidation,
    Citation,
    CitationAIStatus,
    ValidationDecision,
    ValidationStage,
)
from my_app.queries import (
    get_l1_screening_progress_stats,
    get_l2_screening_progress_stats,
)
from my_app.router import route
from my_app.views.screening.components import CitationScreeningProgress
from my_app.views.screening.question_panels import STAGE_MODELS, QuestionPanels
from my_app.views.view_utils import MustAccessReviewMixin
from shortcuts import (
    GenericForm,
    StandardFormMixin,
    cached_property,
    get_object_or_404,
    reverse,
    tdt,
)


class CitationValidationForm(StandardFormMixin, forms.Form):
    decision = forms.ChoiceField(
        label=tdt("Human screening decision"),
        choices=[("", tdt("Clear decision")), *ValidationDecision.choices],
        required=False,
    )
    notes = forms.CharField(
        label=tdt("Notes"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )


class CitationValidationControl:
    def __init__(self, request, citation, stage):
        self.request = request
        self.citation = citation
        self.stage = stage
        self.url = reverse(
            "citation_validation",
            args=[citation.dataset.review_id, citation.pk, stage],
        )

    @cached_property
    def validation(self):
        return (
            self.citation.validations.filter(
                stage=self.stage, decision__isnull=False
            )
            .select_related("user")
            .first()
        )

    @cached_property
    def ai_status(self):
        return getattr(self.citation, f"{self.stage}_ai_status")

    @cached_property
    def ai_baseline(self):
        if self.ai_status == CitationAIStatus.AutoExcluded:
            return ValidationDecision.Out
        if self.ai_status == CitationAIStatus.ConfidentlyIncluded:
            return ValidationDecision.In
        return ""

    def form_attrs(self):
        return {
            "hx_post": self.url,
            "hx_target": "#citation-validation",
            "hx_swap": "outerHTML",
            "hx_sync": "body:replace",
            "hx_select": "#citation-validation",
        }

    def options(self):
        first = self.ai_baseline or ValidationDecision.In
        second = (
            ValidationDecision.Out
            if first == ValidationDecision.In
            else ValidationDecision.In
        )
        first_label = ValidationDecision(first).label
        second_label = ValidationDecision(second).label
        prompt = None
        if self.ai_baseline:
            prompt = h.span[tdt("Was AI correct?")]
            first_label = tdt("Yes, {decision}").format(decision=first_label)
            second_label = tdt("No, {decision}").format(decision=second_label)
        return h.form(
            ".d-flex.flex-wrap.align-items-center.gap-2", **self.form_attrs()
        )[
            h.input(
                type="hidden",
                name="csrfmiddlewaretoken",
                value=get_token(self.request),
            ),
            h.input(type="hidden", name="ai_baseline", value=self.ai_baseline),
            prompt,
            h.button(
                ".btn.btn-outline-success",
                type="submit",
                name="decision",
                value=first,
            )[first_label],
            h.button(
                ".btn.btn-outline-danger",
                type="submit",
                name="decision",
                value=second,
            )[second_label],
        ]

    def edit_modal(self):
        form = CitationValidationForm(
            initial={
                "decision": self.validation.decision,
                "notes": self.validation.notes,
            }
        )
        form_id = "citation-validation-form"
        footer = h.fragment[
            h.button(
                ".btn.btn-secondary", type="button", data_modal_close=True
            )[tdt("Cancel")],
            h.button(".btn.btn-primary", type="submit", form=form_id)[
                tdt("Save")
            ],
        ]
        return ModalComponent(
            title=tdt("Edit screening decision"),
            modal_id="edit-citation-validation",
            footer=footer,
        )[
            h.form(id=form_id, **self.form_attrs())[
                h.input(
                    type="hidden", name="ai_baseline", value=self.ai_baseline
                ),
                h.input(type="hidden", name="edit", value="1"),
                GenericForm(form),
            ]
        ]

    @property
    def human_disagrees(self):
        return bool(
            self.ai_baseline
            and self.validation
            and self.validation.decision != self.ai_baseline
        )

    def ai_decision_line(self):
        decision = h.strong[ValidationDecision(self.ai_baseline).label]
        badge = None
        if self.validation:
            if self.human_disagrees:
                decision = h.s[decision]
                badge = h.span(".badge.text-bg-danger")[
                    h.span(aria_hidden="true")["✕"],
                    " ",
                    tdt("Human disagrees"),
                ]
            else:
                badge = h.span(".badge.text-bg-success")[
                    h.span(aria_hidden="true")["✓"], " ", tdt("Human agrees")
                ]
        return h.div(
            ".d-flex.flex-wrap.align-items-center.gap-2.mb-2",
            id="citation-validation-ai-decision",
            tabindex="-1",
        )[h.span[tdt("AI screening decision:"), " ", decision], badge]

    def summary(self):
        validation = self.validation
        timestamp = timezone.localtime(validation.timestamp)
        answer_model = STAGE_MODELS[self.stage][2]
        notes = None
        if validation.notes.strip():
            notes = h.p(".text-muted.small.mt-2.mb-0")[
                tdt("Notes:"), " ", validation.notes
            ]
        return h.fragment[
            h.div(
                ".d-flex.flex-wrap.align-items-center.gap-2",
                id="citation-validation-human-decision",
                tabindex="-1",
            )[
                h.span[
                    tdt("Human screening decision:"),
                    " ",
                    h.strong[validation.get_decision_display()],
                ],
                h.span(".text-body-secondary")[
                    h.time(datetime=timestamp.isoformat())[
                        formats.date_format(timestamp, "DATETIME_FORMAT")
                    ],
                    f" ({validation.user.pretty_name})",
                ],
                h.button(
                    ".btn.btn-outline-secondary.btn-sm",
                    type="button",
                    hx_get=f"{self.url}?edit=1",
                    hx_select="#edit-citation-validation",
                    hx_target="#modal-slot",
                    hx_swap="innerHTML",
                    aria_label=tdt("Edit screening decision"),
                )[tdt("Edit")],
            ],
            notes,
        ]

    def render(self):
        ai_line = None
        guidance = None
        if self.ai_baseline:
            ai_line = self.ai_decision_line()
        elif self.ai_status == CitationAIStatus.AmbiguouslyIncluded:
            ai_line = h.div(
                ".mb-2",
                id="citation-validation-ai-decision",
                tabindex="-1",
            )[
                tdt("AI screening decision:"),
                " ",
                h.strong(".badge.text-bg-warning")[tdt("Needs human review")],
            ]
        elif self.validation:
            guidance = h.p(".small.mt-2.mb-0")[
                tdt("You can still run AI screening manually if needed.")
            ]
        else:
            ai_line = h.p(
                ".mb-2",
                id="citation-validation-manual-guidance",
                tabindex="-1",
            )[
                tdt(
                    "AI screening is not complete. You can screen this citation manually."
                )
            ]
        content = self.summary() if self.validation else self.options()
        return h.section(
            ".border.rounded.p-3.mb-3",
            id="citation-validation",
            aria_label=tdt("Human validation"),
            hx_get=self.url,
            hx_trigger="citation-answer-saved from:body",
            hx_target="this",
            hx_swap="outerHTML",
            hx_select="#citation-validation",
        )[ai_line, content, guidance]


def validation_citation_queryset(stage):
    queryset = Citation.objects.select_related("dataset")
    if stage == ValidationStage.L1:
        return queryset.add_l1_ai_status()
    return queryset.add_l2_ai_status()


def CitationValidationSection(request, citation, stage):
    annotated = validation_citation_queryset(stage).get(pk=citation.pk)
    return CitationValidationControl(request, annotated, stage).render()


@route(
    "/reviews/<int:review_id>/citations/<int:citation_id>/validation/<str:stage>/",
    name="citation_validation",
)
class CitationValidationView(MustAccessReviewMixin, View):
    @cached_property
    def control(self):
        stage = self.kwargs["stage"]
        if stage not in ValidationStage.values:
            raise Http404
        citation = get_object_or_404(
            validation_citation_queryset(stage),
            pk=self.kwargs["citation_id"],
            dataset__review=self.review,
        )
        return CitationValidationControl(self.request, citation, stage)

    def get(self, request, *args, **kwargs):
        if request.GET.get("edit") and self.control.validation:
            return HttpResponse(self.control.edit_modal())
        return HttpResponse(self.control.render())

    def post(self, request, *args, **kwargs):
        control = self.control
        editing = request.POST.get("edit") == "1"
        form = CitationValidationForm(request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest()
        decision = form.cleaned_data["decision"]
        if not editing and not decision:
            return HttpResponseBadRequest()
        if editing != bool(control.validation):
            return self.updated_response(control)

        assessment = None
        if editing and decision == control.validation.decision:
            assessment = control.validation.ai_decision
        else:
            if request.POST.get("ai_baseline") != control.ai_baseline:
                return self.updated_response(control)
            if decision and control.ai_baseline:
                assessment = AIValidation.Incorrect
                if decision == control.ai_baseline:
                    assessment = AIValidation.Correct

        defaults = {
            "user": request.user,
            "ai_decision": assessment,
            "decision": decision or None,
        }
        if editing:
            defaults["notes"] = form.cleaned_data["notes"]
        control.citation.validations.update_or_create(
            stage=control.stage, defaults=defaults
        )
        del control.validation
        return self.updated_response(control)

    def updated_response(self, control):
        if control.ai_baseline:
            focus_target = "#citation-validation-ai-decision"
        elif control.validation:
            focus_target = "#citation-validation-human-decision"
        elif control.ai_status == CitationAIStatus.AmbiguouslyIncluded:
            focus_target = "#citation-validation-ai-decision"
        else:
            focus_target = "#citation-validation-manual-guidance"
        headers = {"HX-Refocus": focus_target}
        if self.request.POST.get("edit"):
            headers["HX-Trigger-After-Settle"] = "modal-close"
        if control.stage == ValidationStage.L1:
            stats = get_l1_screening_progress_stats(self.review.pk)
        else:
            stats = get_l2_screening_progress_stats(self.review.pk)
        panels = QuestionPanels(control.citation, self.review, control.stage)
        return HttpResponse(
            h.fragment[
                control.render(),
                CitationScreeningProgress(stats, oob=True),
                [
                    panels.panel(question).render_summary(oob=True)
                    for question in panels.questions
                ],
            ],
            headers=headers,
        )
