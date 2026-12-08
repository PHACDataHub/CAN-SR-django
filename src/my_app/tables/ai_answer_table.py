from proj.text import tdt

from my_app.models import (
    L1HumanAnswer,
    L1ScreeningResult,
    L2HumanAnswer,
    L2ScreeningResult,
)

from .answer_table import AnswerTableDef
from .table_framework import DateTimeAttributeColumn


class AIAnswerTableDef(AnswerTableDef):
    def answer_columns(self):
        return [
            *self.ai_columns(prefix="table_ai."),
            *self.human_columns(prefix="table_human."),
            DateTimeAttributeColumn(
                "updated_at",
                tdt("AI answer last updated"),
                attribute="ai_updated_at",
                sort_field="ai_updated_at",
            ),
            DateTimeAttributeColumn(
                "human_updated_at",
                tdt("Human answer last updated"),
                sort_field="human_updated_at",
            ),
        ]


class L1AIAnswerTableDef(AIAnswerTableDef):
    title = tdt("L1 answers")
    stage = "l1"
    result_model = L1ScreeningResult
    answer_model = L1HumanAnswer


class L2AIAnswerTableDef(AIAnswerTableDef):
    title = tdt("L2 answers")
    stage = "l2"
    result_model = L2ScreeningResult
    answer_model = L2HumanAnswer
