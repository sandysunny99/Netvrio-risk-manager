
import pytest

from backend.audit.audit_log import AuditRecordModel, SqlAuditRepository
from backend.db import make_engine


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_managed_db_url_uses_installed_driver_without_sqlite_options(scheme):
    engine = make_engine(f"{scheme}://db.example/ledger?sslmode=require")
    try:
        assert engine.dialect.driver == "psycopg2"
        _, options = engine.dialect.create_connect_args(engine.url)
        assert options["sslmode"] == "require"
        assert options["dbname"] == "ledger"
    finally:
        engine.dispose()


def test_verification_crosses_batch_and_checks_old_rows():
    store = SqlAuditRepository("sqlite:///:memory:")
    for index in range(502):
        store.append_record({"audit_id": str(index), "event_id": str(index)})
    assert store.verify_chain_incremental() and store.verify_chain()
    with store.Session.begin() as session:
        session.query(AuditRecordModel).filter_by(audit_id="500").update({"record_payload": {"changed": True}})
    assert not store.verify_chain()


def test_audit_chain():
    store = SqlAuditRepository("sqlite:///:memory:")
    h1 = store.append_record({"audit_id": "a1", "decision": "ALLOW", "event_id": "1"})
    h2 = store.append_record({"audit_id": "a2", "decision": "BLOCK", "event_id": "2"})
    assert store.verify_chain() is True

    # Tamper
    with store.Session() as session:
        record = session.query(AuditRecordModel).first()
        record.record_payload = {"decision": "TAMPERED", "event_id": "1"}
        session.commit()

    assert store.verify_chain() is False
