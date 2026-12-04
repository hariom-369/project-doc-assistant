from datetime import date
from app.services.retrieval.amendments import Amendment, applicable_amendments, clause_matches
from app.services.retrieval.search import RetrievedPassage, detect_conflicts

G = "grp-spec"


def A(clause, eff, cid=1, title="Circular"):
    return Amendment(cid, G, clause, eff, title)


def test_prefix_matching_is_clause_aware():
    assert clause_matches("4.12", "4.12.3")
    assert clause_matches("4.12.3", "4.12.3")
    assert not clause_matches("4.1", "4.12.3")      # 4.1 must not match 4.12.x


def test_amendment_not_yet_in_force_is_ignored():
    am = [A("4.12.3", date(2025, 6, 1))]
    assert applicable_amendments(am, G, "4.12.3", date(2025, 5, 31)) == []
    assert len(applicable_amendments(am, G, "4.12.3", date(2025, 6, 1))) == 1


def test_latest_amendment_is_last():
    am = [A("4.12.3", date(2025, 6, 1), 2), A("4.12", date(2024, 1, 1), 1)]
    res = applicable_amendments(am, G, "4.12.3", date(2026, 1, 1))
    assert [a.circular_doc_id for a in res] == [1, 2]


def test_other_document_not_affected():
    assert applicable_amendments([A("4.12", date(2024, 1, 1))], "other", "4.12.3", date(2026, 1, 1)) == []


def test_as_on_date_changes_effective_amendment():
    am = [
        A("4.12.3", date(2024, 6, 1), 1, "Circular 01/2024"),
        A("4.12.3", date(2025, 6, 1), 2, "Circular 03/2025"),
    ]
    early = applicable_amendments(am, G, "4.12.3", date(2025, 1, 15))
    late = applicable_amendments(am, G, "4.12.3", date(2025, 6, 15))
    assert [a.circular_doc_id for a in early] == [1]
    assert [a.circular_doc_id for a in late] == [1, 2]


def test_conflict_detection_between_same_rank_docs():
    p1 = RetrievedPassage(
        chunk_id=1, document_id=10, doc_group_id="g1", document_title="Memo North",
        doc_type="other", effective_date=date(2025, 1, 15), package="all", page=1,
        chunk_index=0, chunk_type="text", clause_no=None, heading=None,
        content="For service road wearing courses use VG-30 grade paving bitumen on the 30 mm surface layer.",
        meta={}, score=0.5,
    )
    p2 = RetrievedPassage(
        chunk_id=2, document_id=11, doc_group_id="g2", document_title="Memo South",
        doc_type="other", effective_date=date(2025, 4, 10), package="all", page=1,
        chunk_index=0, chunk_type="text", clause_no=None, heading=None,
        content="For service road wearing courses use VG-40 grade paving bitumen on the 30 mm surface layer.",
        meta={}, score=0.5,
    )
    conflicts = detect_conflicts([p1, p2])
    assert len(conflicts) == 1
    assert conflicts[0].title_a == "Memo North" and conflicts[0].title_b == "Memo South"
