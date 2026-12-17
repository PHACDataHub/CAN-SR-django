"""Adapt table columns and prepared query results to the PHAC Excel writer."""

from html import unescape
from itertools import batched

from django.utils.html import strip_tags

from openpyxl.cell.cell import ERROR_CODES
from openpyxl.cell.rich_text import CellRichText
from phac_aspc.django import excel


def excel_text(value):
    if value is None:
        return ""
    if hasattr(value, "__html__"):
        return unescape(strip_tags(str(value)))
    return str(value)


def excel_cell_value(value):
    value = excel.serialize_value(excel_text(value))
    if value.startswith("=") or value in ERROR_CODES:
        # Keep user-provided text literal, including formula and error strings.
        return CellRichText(value[:32767])
    return value


class ExcelTableColumn(excel.CustomColumn):
    def __init__(self, column):
        super().__init__(
            column.render_plaintext_header(), column.render_plaintext_cell
        )

    def serialize_value(self, value):
        return excel_cell_value(value)


class TableSheetWriter(excel.AbstractSheetWriter):
    def get_header_row(self):
        return [
            excel_cell_value(column.get_header())
            for column in self.get_columns()
        ]


class ExcelTableExportMixin(excel.AbstractExportView):
    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        response["Content-Type"] = (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        return response

    def get_sheetwriter_class(self):
        excel_columns = [
            ExcelTableColumn(column)
            for column in self.table_def.export_columns
        ]

        class ExportWriter(TableSheetWriter):
            sheet_name = "Export"

            columns = excel_columns

        return ExportWriter

    def _get_iterable(self):
        queryset = self.get_queryset()
        return self.prepare_export_records(queryset)

    def prepare_export_records(self, queryset):
        if not self.table_def.export_columns:
            return
        for batch in batched(queryset.iterator(chunk_size=1000), 1000):
            records = list(batch)
            self.table_def.prepare_page(records)
            yield from records
