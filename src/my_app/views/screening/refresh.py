from django.http import Http404, HttpResponse

import htpy as h

from proj.htpy.util import polling_attrs
from proj.text import tdt

from my_app.views.view_utils import url_with_same_params


def citation_list_page_url(request, path, page):
    return url_with_same_params(
        request, path=path, page=page, open_workflow=None
    )


def paginated_citation_response(
    request,
    page_obj,
    component,
    shell_url,
    **response_kwargs,
):
    response_headers = {
        "HX-Push-Url": citation_list_page_url(
            request,
            path=shell_url,
            page=page_obj.number,
        )
    }
    return HttpResponse(
        str(component),
        headers=response_headers,
        **response_kwargs,
    )


def WorkflowRefreshButton():
    return h.div(".mb-3")[
        h.button(
            "#refresh-button.btn.btn-outline-secondary",
            type="button",
        )[tdt("Refresh")],
    ]


def workflow_refresh_attrs(url, *, citations_update=False):
    trigger = "click from:#refresh-button"
    if citations_update:
        trigger += ", citations-update from:body"
    return {
        "class": "workflow-refresh",
        "hx_get": url,
        "hx_target": "this",
        "hx_sync": "body:drop",
        "hx_disabled_elt": "#refresh-button",
        **polling_attrs(trigger),
    }


class WorkflowListRefreshMixin:
    def paginate_queryset(self, queryset, page_size):
        try:
            return super().paginate_queryset(queryset, page_size)
        except Http404:
            if self.request.headers.get("HX-Request") != "true":
                raise
            # Completed tasks can remove the current last page of filtered results.
            paginator = self.get_paginator(queryset, page_size)
            page = paginator.get_page(self.request.GET.get("page", 1))
            return paginator, page, page.object_list, page.has_other_pages()
