import pytest

from rollback_agent.checkpoints import CheckpointManager, _MySQLAdapter


class FakeCursor:
    def __init__(self):
        self.sql = None
        self.params = None
    def execute(self, sql, params=()):
        self.sql, self.params = sql, params
        return self


class FakeConnection:
    def __init__(self):
        self.last_cursor = None
    def cursor(self):
        self.last_cursor = FakeCursor()
        return self.last_cursor


def test_mysql_adapter_translates_table_names_and_placeholders_without_double_prefix():
    raw = FakeConnection()
    db = _MySQLAdapter(raw, "ra_test123")
    db.execute("SELECT * FROM checkpoints WHERE checkpoint_id=?", ("cp_1",))
    assert raw.last_cursor.sql == "SELECT * FROM ra_test123_checkpoints WHERE checkpoint_id=%s"
    assert raw.last_cursor.params == ("cp_1",)
    db.execute("CREATE TABLE IF NOT EXISTS ra_test123_events (event_id INT)")
    assert raw.last_cursor.sql == "CREATE TABLE IF NOT EXISTS ra_test123_events (event_id INT)"


def test_unknown_database_backend_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="ROLLBACK_AGENT_DB"):
        CheckpointManager(tmp_path / "store", database="postgres")
