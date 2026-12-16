from my_app.router import route
from my_app.tables.ai_answer_table import (
    L1AIAnswerTableDef,
    L2AIAnswerTableDef,
)
from my_app.tables.excel import ExcelTableExportMixin
from shortcuts import reverse

from .common import ReviewTableView


@route(
    "/reviews/<int:review_id>/tables/l1-ai-answers/", name="l1_ai_answer_table"
)
class L1AIAnswerTableView(ReviewTableView):
    table_def_class = L1AIAnswerTableDef

    def get_excel_export_url(self):
        return reverse("l1_ai_answer_table_excel", args=[self.review.pk])


@route(
    "/reviews/<int:review_id>/tables/l1-ai-answers/excel/",
    name="l1_ai_answer_table_excel",
)
class L1AIAnswerTableExcelView(ExcelTableExportMixin, L1AIAnswerTableView):
    filename = "l1-ai-answers.xlsx"


@route(
    "/reviews/<int:review_id>/tables/l2-ai-answers/", name="l2_ai_answer_table"
)
class L2AIAnswerTableView(ReviewTableView):
    table_def_class = L2AIAnswerTableDef

    def get_excel_export_url(self):
        return reverse("l2_ai_answer_table_excel", args=[self.review.pk])


@route(
    "/reviews/<int:review_id>/tables/l2-ai-answers/excel/",
    name="l2_ai_answer_table_excel",
)
class L2AIAnswerTableExcelView(ExcelTableExportMixin, L2AIAnswerTableView):
    filename = "l2-ai-answers.xlsx"
