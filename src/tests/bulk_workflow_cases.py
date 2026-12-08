from my_app.model_factories import (
    CitationDatasetFactory,
    CitationFactory,
    CitationValidationFactory,
    DocumentFactory,
    FigureExtractionResultFactory,
    L1ScreeningQuestionFactory,
    L1ScreeningQuestionOptionFactory,
    L2ScreeningQuestionFactory,
    ParameterFactory,
    ReviewFactory,
    TextExtractionResultFactory,
)


def bulk_context(phase, count=2):
    review = ReviewFactory()
    dataset = CitationDatasetFactory(review=review)
    citations = [CitationFactory(dataset=dataset) for _ in range(count)]
    if phase == 1:
        question = L1ScreeningQuestionFactory(review=review)
        option = L1ScreeningQuestionOptionFactory(question=question)
    else:
        question = ParameterFactory(review=review)
        option = None
        L2ScreeningQuestionFactory(review=review)
        for citation in citations:
            citation.document = DocumentFactory()
            citation.save()
            TextExtractionResultFactory(
                document=citation.document, status="completed"
            )
            FigureExtractionResultFactory(
                document=citation.document, status="completed"
            )
            CitationValidationFactory(citation=citation, stage="l2")
    return review, citations, question, option
