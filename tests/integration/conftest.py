"""Database fixtures. Every test database is created fresh on the isolated V2.1 server (port 5433) and dropped at the
end of the session; nothing else on the machine is touched. If the server is not running the tests are skipped
with an instruction (they are reported as skipped, never as passed)."""
import uuid
import psycopg
import pytest
from backend.researchmind import settings
from backend.researchmind.migrate import apply_migrations

pytestmark = pytest.mark.db


def _admin() -> psycopg.Connection:
    return psycopg.connect(settings.dsn("postgres"), autocommit=True)


@pytest.fixture(scope="session")
def make_db():
    created = []

    def factory(migrate: bool = True) -> str:
        name = f"rm_test_{uuid.uuid4().hex[:12]}"
        try:
            admin = _admin()
        except Exception as e:  # server not up
            pytest.skip(f"V2.1 test database not reachable on port 5433 ({e}); run: docker compose up -d db")
        with admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        created.append(name)
        if migrate:
            with psycopg.connect(settings.dsn(name), autocommit=True) as c:
                apply_migrations(c)
        return name

    yield factory
    if created:
        with _admin() as admin:
            for n in created:
                admin.execute(f'DROP DATABASE IF EXISTS "{n}" WITH (FORCE)')


@pytest.fixture(scope="session")
def test_db(make_db) -> str:
    return make_db()


@pytest.fixture
def conn(test_db):
    """Plain transactional connection; whatever a test writes is rolled back afterwards."""
    c = psycopg.connect(settings.dsn(test_db) + " options='-c search_path=researchmind,public'")
    yield c
    c.rollback()
    c.close()
