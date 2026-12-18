import pytest
from app.agent.sql_guard import SQLValidationError, validate_readonly_sql


def test_allows_valid_select_and_adds_default_limit():
    sql = validate_readonly_sql(
        "SELECT s.name, d.version FROM services s JOIN deployments d ON s.service_id = d.service_id"
    )
    assert sql.endswith("LIMIT 25")


def test_caps_excessive_limit_to_50():
    sql = validate_readonly_sql("SELECT name FROM services LIMIT 500")
    assert "LIMIT 50" in sql
    assert "500" not in sql


def test_allows_cte_with_select():
    sql = validate_readonly_sql(
        "WITH recent AS (SELECT service_id, version FROM deployments LIMIT 10) "
        "SELECT s.name, r.version FROM services s JOIN recent r ON s.service_id = r.service_id"
    )
    assert sql.startswith("WITH recent")


@pytest.mark.parametrize(
    "bad_sql",
    [
        "",
        "DELETE FROM services",
        "DROP TABLE alerts",
        "INSERT INTO services VALUES ('x')",
        "UPDATE deployments SET status = 'ok'",
        "SELECT * FROM services; DROP TABLE alerts",
        "SELECT * FROM services -- comment",
        "SELECT * FROM services /* block */",
        "SELECT * FROM triage_runs",
        "SELECT * FROM pg_catalog.pg_shadow",
        "SELECT pg_terminate_backend(123) FROM services",
    ],
)
def test_rejects_unsafe_or_unlisted_sql(bad_sql: str):
    with pytest.raises(SQLValidationError):
        validate_readonly_sql(bad_sql)
