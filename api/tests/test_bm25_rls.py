"""Decides whether pg_textsearch can be trusted with row-level security on (design, section 7)."""

import pytest

from app.db import company_tx

KEYWORD_SQL = """
SELECT id FROM (
  SELECT id, text <@> to_bm25query(%(q)s, 'chunk_text_bm25') AS score
  FROM chunk ORDER BY score LIMIT %(limit)s
) best WHERE score < 0
"""


def keyword_ids(conn, query, limit):
    return [r["id"] for r in conn.execute(KEYWORD_SQL, {"q": query, "limit": limit})]


@pytest.fixture
def seeded(make_company, make_folder, make_document, db):
    """A big company full of 'toluene' beside a small one with five mentions."""

    def seed(name, count, text):
        company = make_company(name)
        folder = make_folder(company)
        document = make_document(folder)
        with db.transaction():
            db.execute("SELECT set_config('app.company_id', %s, true)", [str(company.id)])
            rows = db.execute(
                """INSERT INTO chunk
                   (company_id, folder_id, document_id, position, page_from, page_to, text)
                   SELECT %s, %s, %s, n, 1, 1, %s FROM generate_series(1, %s) n RETURNING id""",
                [company.id, folder.id, document.id, text, count],
            ).fetchall()
        return company, {r[0] for r in rows}

    big = seed("Big", 2000, "toluene toluene toluene")
    small = seed("Small", 5, "toluene drum storage")
    db.execute("ANALYZE chunk")
    return big, small


@pytest.mark.parametrize("plan", ["planner's choice", "index forced"])
def test_bm25_returns_all_of_a_small_companys_matches(seeded, plan):
    _, (small, ids) = seeded
    with company_tx(small.id) as conn:
        if plan == "index forced":
            conn.execute("SET LOCAL enable_seqscan = off")
            conn.execute("SET LOCAL enable_bitmapscan = off")
            conn.execute("SET LOCAL enable_sort = off")
            explained = conn.execute("EXPLAIN " + KEYWORD_SQL, {"q": "toluene", "limit": 40})
            assert "chunk_text_bm25" in str(explained.fetchall())
        assert set(keyword_ids(conn, "toluene", 40)) == ids


def test_words_that_do_not_match_return_nothing(seeded):
    _, (small, _) = seeded
    with company_tx(small.id) as conn:
        assert keyword_ids(conn, "benzene", 40) == []


def test_hindi_words_match(make_company, make_folder, make_document, make_chunk):
    folder = make_folder(make_company("Hindi"))
    document = make_document(folder)
    wanted = make_chunk(folder, document, "सुरक्षा दस्ताने पहनना अनिवार्य है")
    make_chunk(folder, document, "भुगतान तीस दिन में करें", position=1)
    with company_tx(folder.company.id) as conn:
        assert keyword_ids(conn, "सुरक्षा दस्ताने", 40) == [wanted.id]
