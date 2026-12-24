import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from my_app.models import Citation, ProspectiveCitation


def citation_identifiers(citation):
    doi = citation.doi.strip().casefold()
    doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", doi)
    pmid = next(
        (
            str(value).strip()
            for key, value in citation.data.items()
            if key.strip().casefold() == "pmid" and value
        ),
        "",
    )
    identifiers = {}
    if re.fullmatch(r"10\.\d{4,}/\S+", doi):
        identifiers["doi"] = doi
    if re.fullmatch(r"[1-9][0-9]*", pmid):
        identifiers["pmid"] = pmid
    return identifiers


def normalized_words(value):
    return tuple(
        re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    )


def title_terms(words):
    return {word for word in words if len(word) >= 4 and not word.isdecimal()}


@dataclass
class TitleDetails:
    words: tuple[str, ...]
    main_title: tuple[str, ...]
    terms: set[str]
    authors: frozenset[str]
    year: str

    @classmethod
    def from_citation(cls, citation):
        data = {
            key.strip().casefold(): value
            for key, value in citation.data.items()
        }
        authors = data.get("authors") or data.get("author") or ""
        year = str(
            data.get("year") or data.get("publication year") or ""
        ).strip()
        main_title = unicodedata.normalize("NFKC", citation.title).partition(
            ":"
        )[0]
        words = normalized_words(citation.title)
        return cls(
            words,
            normalized_words(main_title),
            title_terms(words),
            frozenset(
                word
                for word in normalized_words(str(authors))
                if len(word) > 1
            ),
            year if re.fullmatch(r"[0-9]{4}", year) else "",
        )


def similar_titles(left, right):
    titles = sorted((" ".join(left.words), " ".join(right.words)))
    if len(titles[0]) < 12 or len(titles[1]) < 12:
        return False
    if 2 * min(map(len, titles)) < 0.85 * sum(map(len, titles)):
        return False
    scorer = SequenceMatcher(None, *titles)
    if scorer.quick_ratio() < 0.85:
        return False
    score = scorer.ratio()
    if score >= 0.9:
        return True
    shared_author = bool(left.authors & right.authors)
    conflicting_years = left.year and right.year and left.year != right.year
    return shared_author and not conflicting_years and score >= 0.85


@dataclass(frozen=True)
class PossibleMatch:
    left: ProspectiveCitation
    right: Citation | ProspectiveCitation
    reason: str


class CitationMatchIndex:
    def __init__(self, citations):
        self.identifiers = defaultdict(set)
        for citation in citations:
            self.add(citation)

    def add(self, citation):
        for identifier in citation_identifiers(citation).items():
            self.identifiers[identifier].add(citation)

    def identifier_matches(self, citation):
        matches = set()
        for identifier in citation_identifiers(citation).items():
            matches.update(self.identifiers.get(identifier, ()))
        return matches

    def confident_match(self, citation):
        matches = self.identifier_matches(citation)
        if len(matches) != 1:
            return None
        match = next(iter(matches))
        existing = citation_identifiers(match)
        if all(
            existing.get(kind, value) == value
            for kind, value in citation_identifiers(citation).items()
        ):
            return match
        return None


class PossibleMatchIndex(CitationMatchIndex):
    def __init__(self, citations):
        self.details = {}
        self.titles = defaultdict(set)
        self.main_titles = defaultdict(set)
        self.terms = defaultdict(set)
        super().__init__(citations)

    def add(self, citation):
        super().add(citation)
        details = TitleDetails.from_citation(citation)
        self.details[citation] = details
        if details.words:
            self.titles[details.words].add(citation)
        if len(details.main_title) >= 4:
            self.main_titles[details.main_title].add(citation)
        for term in details.terms:
            self.terms[term].add(citation)

    def possible_matches(self, citation):
        details = self.details[citation]
        matches = dict.fromkeys(
            self.identifier_matches(citation), "shared_identifier"
        )
        for match in self.titles.get(details.words, ()):
            matches.setdefault(match, "exact_title")
        for match in self.main_titles.get(details.main_title, ()):
            matches.setdefault(match, "similar_title")
        # Common search terms provide little value when selecting fuzzy candidates.
        common_term_limit = max(100, len(self.details) // 5)
        candidates = set()
        for term in details.terms:
            postings = self.terms[term]
            if len(postings) <= common_term_limit:
                candidates.update(postings)
        matches.pop(citation, None)
        candidates.discard(citation)
        for candidate in candidates.difference(matches):
            other = self.details[candidate]
            shared = len(details.terms & other.terms)
            if 2 * shared < min(len(details.terms), len(other.terms)):
                continue
            if similar_titles(details, other):
                matches[candidate] = "similar_title"
        return matches


def dataset_citations(import_request):
    return (
        Citation.objects.filter(dataset_id=import_request.dataset_id)
        .only("id", "title", "doi", "data")
        .order_by("id")
    )


def confident_duplicates(import_request, rows):
    index = CitationMatchIndex(dataset_citations(import_request))
    rows = rows.only("id", "source", "doi", "data").order_by("id")
    for row in rows:
        match = index.confident_match(row)
        if match is not None:
            yield PossibleMatch(row, match, "shared_identifier")
        else:
            index.add(row)


def delete_confident_duplicates(import_request):
    """Remove confident duplicates in this request and return counts by source."""
    rows = import_request.prospective_citations.all()
    removed = defaultdict(int)
    duplicate_ids = []
    for pair in confident_duplicates(import_request, rows):
        duplicate_ids.append(pair.left.pk)
        removed[pair.left.source] += 1
    if duplicate_ids:
        rows.filter(pk__in=duplicate_ids).delete()
    return removed


def possible_match_pairs(import_request):
    index = PossibleMatchIndex(dataset_citations(import_request))
    rows = list(
        import_request.prospective_citations.filter(
            is_machine_identified_duplicate=False
        )
        .exclude(decision=ProspectiveCitation.Decision.DUPLICATE)
        .only("id", "request_id", "title", "doi", "data")
        .order_by("id")
    )
    for row in rows:
        index.add(row)
    seen = set()
    for row in rows:
        for other, reason in index.possible_matches(row).items():
            if other not in seen:
                yield PossibleMatch(row, other, reason)
        seen.add(row)


def find_possible_matches(import_request):
    """Compare staged rows to their batch and destination in two queries."""
    matches = defaultdict(set)
    for pair in possible_match_pairs(import_request):
        matches[pair.left].add(pair.right)
        if not isinstance(pair.right, Citation):
            matches[pair.right].add(pair.left)
    return dict(matches)


def find_possible_match_groups(import_request):
    return group_match_pairs(possible_match_pairs(import_request))


def group_match_pairs(pairs):
    """Return connected groups of direct matches and their reasons."""
    edges = defaultdict(set)
    for pair in pairs:
        edges[pair.left].add(pair)
        edges[pair.right].add(pair)

    groups = []
    while edges:
        frontier = [next(iter(edges))]
        group = set()
        while frontier:
            for pair in edges.pop(frontier.pop(), ()):
                if pair not in group:
                    group.add(pair)
                    frontier.extend((pair.left, pair.right))
        groups.append(group)
    return groups
