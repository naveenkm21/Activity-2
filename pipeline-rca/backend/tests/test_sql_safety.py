import duckdb
import pytest

from app.sqlsafety.executor import ReadOnlyExecutor
from app.sqlsafety.validator import validate_select

TABLES = {"fct_revenue", "stg_transactions"}


@pytest.mark.parametrize("sql", [
    "DROP TABLE fct_revenue", "DELETE FROM fct_revenue", "UPDATE fct_revenue SET revenue = 0",
    "INSERT INTO fct_revenue VALUES (1)", "CREATE TABLE x AS SELECT 1", "ALTER TABLE fct_revenue ADD COLUMN x INT",
    "SELECT 1; DROP TABLE fct_revenue", "ATTACH 'other.db'", "PRAGMA database_list", "COPY fct_revenue TO 'out.csv'",
    "INSTALL httpfs", "LOAD httpfs", "SELECT * FROM read_csv('secrets.csv')", "SELECT getenv('HOME')",
    "SELECT * FROM secret_table", "SELECT * FROM other.main.fct_revenue", "SET threads = 1", "",
])
def test_rejects_unsafe(sql):
    assert not validate_select(sql, TABLES).ok


def test_accepts_select_and_enforces_limit():
    r = validate_select("WITH a AS (SELECT * FROM fct_revenue) SELECT COUNT(*) FROM a LIMIT 100000", TABLES, max_rows=50)
    assert r.ok and r.sql.endswith("LIMIT 50") and r.tables == ("fct_revenue",)


def test_executor_is_read_only_and_audited(tmp_path):
    db = tmp_path / "wh.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE fct_revenue AS SELECT 1 AS id, 10.5 AS revenue")
    con.close()
    seen = []
    ex = ReadOnlyExecutor(db, audit=seen.append)
    ok = ex.run("SELECT SUM(revenue) AS s FROM fct_revenue", purpose="t", agent="test")
    assert ok.ok and ok.scalar() == 10.5
    bad = ex.run("DELETE FROM fct_revenue", purpose="t", agent="test")
    assert bad.validation_status == "rejected"
    assert [r.validation_status for r in seen] == ["accepted", "rejected"]
    # even bypassing the validator, the connection itself is read-only
    with pytest.raises(duckdb.Error):
        ex._connect().execute("DELETE FROM fct_revenue")
