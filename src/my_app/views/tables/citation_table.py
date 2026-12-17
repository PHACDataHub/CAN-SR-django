from my_app.router import route
from my_app.tables.citation_table import CitationTableDef
from my_app.tables.excel import ExcelTableExportMixin
from shortcuts import reverse

from .common import ReviewTableView


@route("/reviews/<int:review_id>/tables/citations/", name="citation_table")
class CitationTableView(ReviewTableView):
    table_def_class = CitationTableDef

    def get_excel_export_url(self):
        return reverse("citation_table_excel", args=[self.review.pk])


@route(
    "/reviews/<int:review_id>/tables/citations/excel/",
    name="citation_table_excel",
)
class CitationTableExcelView(ExcelTableExportMixin, CitationTableView):
    filename = "citations.xlsx"
