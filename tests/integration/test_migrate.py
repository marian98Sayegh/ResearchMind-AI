"""Migration runner: atomic (DDL + history in one transaction), serialized by an advisory lock, tamper-evident."""
import threading
import psycopg
import pytest
from backend.researchmind import settings
from backend.researchmind.migrate import apply_migrations

pytestmark = pytest.mark.db


def sql(body: str) -> str:
    return f"BEGIN;\n{body}\nCOMMIT;\n"


def write(tmp_path, **files):
    for name, body in files.items():
        (tmp_path / f"{name}.sql").write_text(body, encoding="utf-8")
    return tmp_path


def connect(db):
    return psycopg.connect(settings.dsn(db), autocommit=True)


def tables(c):
    return {r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}


def history(c):
    return [r[0] for r in c.execute("SELECT filename FROM public.rm_migrations ORDER BY filename")]


def test_failure_rolls_back_the_failing_file_only(make_db, tmp_path):
    d = write(tmp_path, **{"001_ok": sql("CREATE TABLE t1 (x int);"),
                           "002_bad": sql("CREATE TABLE t2 (x int);\nSELECT 1/0;")})
    with connect(make_db(migrate=False)) as c:
        with pytest.raises(psycopg.errors.DivisionByZero):
            apply_migrations(c, d)
        assert c.info.transaction_status == psycopg.pq.TransactionStatus.IDLE   # connection is usable
        assert "t1" in tables(c) and "t2" not in tables(c)                      # t2's DDL rolled back
        assert history(c) == ["001_ok.sql"]                                     # and not recorded


def test_history_insert_failure_rolls_back_the_ddl(make_db, tmp_path):
    # The body drops the history table, so the history INSERT fails after the DDL succeeded: everything must undo.
    d = write(tmp_path, **{"001_ok": sql("CREATE TABLE t1 (x int);"),
                           "002_sabotage": sql("CREATE TABLE t3 (x int);\nDROP TABLE public.rm_migrations;")})
    with connect(make_db(migrate=False)) as c:
        with pytest.raises(psycopg.errors.UndefinedTable):
            apply_migrations(c, d)
        assert "t3" not in tables(c)
        assert "rm_migrations" in tables(c) and history(c) == ["001_ok.sql"]


def test_concurrent_runners_apply_each_migration_exactly_once(make_db, tmp_path):
    d = write(tmp_path, **{"001_slow": sql("SELECT pg_sleep(1.5);\nCREATE TABLE slow (x int);")})
    db = make_db(migrate=False)
    barrier, results, errors = threading.Barrier(2), [], []

    def worker():
        try:
            with connect(db) as c:
                barrier.wait()
                results.append(apply_migrations(c, d))
        except Exception as e:  # pragma: no cover - reported by the assertion below
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert sorted(results) == [[], ["001_slow.sql"]]
    with connect(db) as c:
        assert history(c) == ["001_slow.sql"]


def test_rerun_is_a_noop_and_edited_files_are_refused(make_db, tmp_path):
    d = write(tmp_path, **{"001_a": sql("CREATE TABLE a (x int);")})
    with connect(make_db(migrate=False)) as c:
        assert apply_migrations(c, d) == ["001_a.sql"]
        assert apply_migrations(c, d) == []
        (d / "001_a.sql").write_text(sql("CREATE TABLE a (x int, y int);"), encoding="utf-8")
        with pytest.raises(RuntimeError, match="changed after it was applied"):
            apply_migrations(c, d)


@pytest.mark.parametrize("body", ["CREATE TABLE t (x int);",                                  # no BEGIN/COMMIT
                                  "BEGIN;\nCREATE TABLE t (x int);\nCOMMIT;\nBEGIN;\nCOMMIT;",  # a second transaction
                                  "BEGIN;\nCREATE TABLE t (x int);\nROLLBACK;\nCOMMIT;"])
def test_files_that_could_escape_the_transaction_are_refused(make_db, tmp_path, body):
    d = write(tmp_path, **{"001_x": body})
    with connect(make_db(migrate=False)) as c:
        with pytest.raises(ValueError, match="BEGIN; and COMMIT;"):
            apply_migrations(c, d)
        assert tables(c) == set()  # nothing committed at all, not even the history table


def test_runner_refuses_a_connection_with_an_open_transaction(make_db, tmp_path):
    with psycopg.connect(settings.dsn(make_db(migrate=False))) as c:  # non-autocommit
        c.execute("SELECT 1")
        with pytest.raises(RuntimeError, match="no open transaction"):
            apply_migrations(c, write(tmp_path, **{"001_a": sql("SELECT 1;")}))
