from itertools import cycle

from django import forms
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.views.decorators.vary import vary_on_headers

from markupsafe import Markup

from proj.htpy.components import PercentFormatter

from my_app.constants import DEFAULT_CONFIDENCE
from my_app.models import (
    CitationAIStatus,
    L1ScreeningQuestion,
    L2ScreeningQuestion,
)
from my_app.queries import ReviewStage, get_citations_for_stage
from my_app.router import route
from my_app.views.screening_criteria import L1FormsetAdapter, L2FormsetAdapter
from my_app.views.view_utils import MustAccessReviewMixin, url_with_same_params
from shortcuts import BasePageTemplate, HtpyTemplateMixin
from shortcuts import breadcrumbs as bc
from shortcuts import cached_property
from shortcuts import htpy as h
from shortcuts import reverse, tdt


class ConfidenceField(forms.FloatField):
    def __init__(self, **kwargs):
        super().__init__(
            min_value=0,
            max_value=1,
            required=False,
            widget=forms.NumberInput(attrs={"class": "form-control"}),
            **kwargs,
        )


class ReviewThresholdForm(forms.Form):
    confidence = ConfidenceField(label=tdt("Review-wide confidence"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["confidence"].widget.attrs["placeholder"] = str(
            DEFAULT_CONFIDENCE
        )


class QuestionThresholdForm(forms.Form):
    question_id = forms.IntegerField(widget=forms.HiddenInput)
    confidence = ConfidenceField()

    def __init__(self, *args, questions, index, fallback, **kwargs):
        super().__init__(*args, **kwargs)
        if index is not None and index < len(questions):
            question = questions[index]
            self.fields["confidence"].label = question.question_text
            self.fields["confidence"].widget.attrs["placeholder"] = str(
                fallback
            )


class BaseQuestionThresholdFormSet(forms.BaseFormSet):
    def __init__(self, *args, questions, fallback, **kwargs):
        self.questions = questions
        self.fallback = fallback
        super().__init__(
            *args,
            initial=[
                {"question_id": question.pk, "confidence": question.confidence}
                for question in questions
            ],
            **kwargs,
        )

    def get_form_kwargs(self, index):
        return {
            "questions": self.questions,
            "index": index,
            "fallback": self.fallback,
        }

    def clean(self):
        if any(self.errors):
            return
        if [row.get("question_id") for row in self.cleaned_data] != [
            question.pk for question in self.questions
        ]:
            raise forms.ValidationError(
                tdt(
                    "The screening questions changed. Reset the preview and try again."
                )
            )


QuestionThresholdFormSet = forms.formset_factory(
    QuestionThresholdForm, formset=BaseQuestionThresholdFormSet, extra=0
)


def ThresholdInput(field, row_class="row.align-items-start.mb-3"):
    return h.div(f".{row_class}")[
        h.label(".col-sm-8.col-form-label", for_=field.id_for_label)[
            field.label
        ],
        h.div(".col-sm-4")[Markup(str(field)), Markup(str(field.errors))],
    ]


def ThresholdForm(view):
    return h.form(
        ".border.rounded.p-3.mb-4", method="get", action=view.request.path
    )[
        h.p(".small.text-body-secondary")[
            tdt("Preview only. Changes are never saved. "),
            h.a(href=view.question_settings_url)[
                tdt("Questions can be modified here.")
            ],
        ],
        ThresholdInput(view.review_form["confidence"]),
        h.p(".small.text-body-secondary")[
            tdt(
                "Leave a question blank to use the review-wide confidence. "
                "Leave the review-wide confidence blank to use the app default."
            )
        ],
        Markup(str(view.question_forms.management_form)),
        Markup(str(view.question_forms.non_form_errors())),
        h.div(".mb-3")[
            [
                [
                    Markup(str(form["question_id"])),
                    Markup(str(form["question_id"].errors)),
                    ThresholdInput(form["confidence"], row_class),
                ]
                for form, row_class in zip(
                    view.question_forms,
                    cycle(
                        (
                            "row.gx-3.mx-0.py-2.bg-light",
                            "row.gx-3.mx-0.py-2",
                        )
                    ),
                )
            ]
        ],
        h.button(".btn.btn-primary.me-2", type="submit")[
            tdt("Preview thresholds")
        ],
        h.a(".btn.btn-outline-secondary", href=view.request.path)[
            tdt("Reset")
        ],
    ]


def ai_status_counts(citations, status_field):
    grouped = dict(
        citations.order_by()
        .values_list(status_field)
        .annotate(count=Count("pk"))
    )
    return {
        status: grouped.get(status.value, 0) for status in CitationAIStatus
    }


def StatusCountChange(current, hypothetical):
    difference = hypothetical - current
    amount = "0"
    if difference:
        amount = f"{difference:+d}"
    if current == 0 and difference:
        return h.span[
            amount,
            " (",
            h.span(aria_label=tdt("Percentage change unavailable"))["—"],
            ")",
        ]
    percent = 0
    if current:
        percent = abs(difference) / current
    return f"{amount} ({PercentFormatter(percent)})"


def PreviewStatusRow(status, current, hypothetical):
    label = status.label
    row_class = None
    if status == CitationAIStatus.AmbiguouslyIncluded:
        label = tdt("Needs human review")
        row_class = "fw-bold"
    return h.tr(class_=row_class)[
        h.th(scope="row", class_=row_class or "fw-normal")[label],
        h.td(".text-end")[str(current)],
        h.td(".text-end")[str(hypothetical)],
        h.td(".text-end")[StatusCountChange(current, hypothetical)],
    ]


def PreviewStatusTable(current, hypothetical):
    return h.div(".table-responsive.mb-4")[
        h.table(".table.table-striped.table-hover.mb-0")[
            h.caption(".caption-top.text-body.fw-semibold")[
                tdt("AI status counts")
            ],
            h.thead[
                h.tr[
                    h.th(scope="col")[tdt("Status")],
                    h.th(".text-end", scope="col")[tdt("Current")],
                    h.th(".text-end", scope="col")[tdt("New thresholds")],
                    h.th(".text-end", scope="col")[tdt("Change")],
                ]
            ],
            h.tbody[
                [
                    PreviewStatusRow(
                        status, current[status], hypothetical[status]
                    )
                    for status in CitationAIStatus
                ]
            ],
        ]
    ]


def PreviewPagination(request, page):
    last = page.paginator.num_pages
    destinations = []
    if page.number > 2:
        destinations.append((tdt("First"), 1))
    if page.has_previous():
        destinations.append((tdt("Previous"), page.previous_page_number()))
    if page.has_next():
        destinations.append((tdt("Next"), page.next_page_number()))
    if page.number < last - 1:
        destinations.append((tdt("Last"), last))

    return h.nav(
        ".d-flex.flex-wrap.gap-3",
        aria_label=tdt("Human review citations pagination"),
    )[
        h.span(aria_current="page")[
            tdt("Page {page} of {total}").format(page=page.number, total=last)
        ],
        [
            h.a(
                href=(url := url_with_same_params(request, page_num=number)),
                hx_get=url,
                hx_target="#ambiguous-citations",
                hx_swap="innerHTML",
                hx_push_url="true",
            )[label]
            for label, number in destinations
        ],
    ]


def AmbiguousCitationList(view):
    citations = (
        view.preview_citations.filter(
            **{view.status_field: CitationAIStatus.AmbiguouslyIncluded}
        )
        .order_by("order", "pk")
        .values_list("pk", "title")
    )
    page = Paginator(citations, view.paginate_by).get_page(
        view.request.GET.get("page_num")
    )
    rows = [
        h.tr[
            h.td[str(pk)],
            h.td[
                h.a(href=view.detail_url(pk))[
                    title or tdt("Untitled citation")
                ]
            ],
        ]
        for pk, title in page
    ]
    if not rows:
        return h.p(".text-body-secondary")[
            tdt("No citations need human review.")
        ]
    return h.fragment[
        h.table(".table.table-sm")[
            h.thead[
                h.tr[
                    h.th(scope="col")[tdt("ID")],
                    h.th(scope="col")[tdt("Title")],
                ]
            ],
            h.tbody[rows],
        ],
        PreviewPagination(view.request, page),
    ]


class ThresholdPreviewPage(BasePageTemplate):
    def head_title(self):
        return self.context["view"].title

    def content(self):
        view = self.context["view"]
        current = ai_status_counts(view.current_citations, view.status_field)
        hypothetical = current
        if view.preview_citations is not view.current_citations:
            hypothetical = ai_status_counts(
                view.preview_citations, view.status_field
            )
        return [
            bc.BreadcrumbTrailForReview(view.review)[
                bc.BreadcrumbItem(label=view.stage.label, href=view.list_url),
                bc.BreadcrumbItem(label=tdt("Workload reduction")),
            ],
            h.h1[view.title],
            ThresholdForm(view),
            PreviewStatusTable(current, hypothetical),
            h.h2("#ambiguous-citations-title")[
                tdt("Citations needing human review (with new thresholds)")
            ],
            h.section(
                id="ambiguous-citations",
                aria_labelledby="ambiguous-citations-title",
                tabindex="-1",
                **{"hx-on::after-swap": "this.focus()"},
            )[AmbiguousCitationList(view)],
        ]


class ThresholdPreviewView(MustAccessReviewMixin, HtpyTemplateMixin):
    template_component = ThresholdPreviewPage
    paginate_by = 50

    @cached_property
    def review_form(self):
        return ReviewThresholdForm(
            self.form_data,
            initial={"confidence": self.review.confidence},
        )

    @cached_property
    def form_data(self):
        if (
            "questions-TOTAL_FORMS" in self.request.GET
            or "confidence" in self.request.GET
        ):
            return self.request.GET
        return None

    @cached_property
    def question_settings_url(self):
        url = reverse("screening_criteria", args=[self.review.pk])
        return f"{url}#{self.question_adapter.get_section_name()}"

    @cached_property
    def review_threshold(self):
        value = self.review.confidence
        if self.review_form.is_valid():
            value = self.review_form.cleaned_data["confidence"]
        if value is None:
            return DEFAULT_CONFIDENCE
        return value

    @cached_property
    def question_forms(self):
        questions = list(
            self.question_model.active_objects.filter(
                review=self.review, disable_screening=False
            ).order_by("pk")
        )
        return QuestionThresholdFormSet(
            self.form_data,
            prefix="questions",
            questions=questions,
            fallback=self.review_threshold,
        )

    @cached_property
    def citations(self):
        return get_citations_for_stage(self.review.pk, self.stage)

    @cached_property
    def current_citations(self):
        return self.annotate_status(self.citations)

    @cached_property
    def preview_citations(self):
        if (
            not self.review_form.is_valid()
            or not self.question_forms.is_valid()
        ):
            return self.current_citations
        return self.annotate_status(
            self.citations,
            review_threshold=self.review_threshold,
            question_thresholds={
                row["question_id"]: row["confidence"]
                for row in self.question_forms.cleaned_data
            },
        )

    @method_decorator(vary_on_headers("HX-Target"))
    def get(self, request, *args, **kwargs):
        if request.headers.get("HX-Target") == "ambiguous-citations":
            return HttpResponse(AmbiguousCitationList(self))
        return self.render_to_response(self.get_context_data(view=self))


@route(
    "/reviews/<int:review_id>/screening_l1/threshold_preview/",
    name="l1_threshold_preview",
)
class L1ThresholdPreviewView(ThresholdPreviewView):
    stage = ReviewStage.L1_SCREENING
    question_adapter = L1FormsetAdapter
    question_model = L1ScreeningQuestion
    status_field = "l1_ai_status"
    title = tdt("L1 workload reduction")

    @property
    def list_url(self):
        return reverse("l1_citations_list", args=[self.review.pk])

    def detail_url(self, pk):
        return reverse("l1_citation_detail", args=[self.review.pk, pk])

    def annotate_status(self, citations, **kwargs):
        return citations.add_l1_ai_status(**kwargs)


@route(
    "/reviews/<int:review_id>/screening_l2/threshold_preview/",
    name="l2_threshold_preview",
)
class L2ThresholdPreviewView(ThresholdPreviewView):
    stage = ReviewStage.L2_SCREENING
    question_adapter = L2FormsetAdapter
    question_model = L2ScreeningQuestion
    status_field = "l2_ai_status"
    title = tdt("L2 workload reduction")

    @property
    def list_url(self):
        return reverse("l2_citations_list", args=[self.review.pk])

    def detail_url(self, pk):
        return reverse("l2_citation_detail", args=[self.review.pk, pk])

    def annotate_status(self, citations, **kwargs):
        return citations.add_l2_ai_status(**kwargs)
