import ast
import pathlib
import sqlite3

DB = (pathlib.Path(__file__).resolve().parent.parent / "app" / "db.py").read_text("utf-8")


def _literal(name):
    for n in ast.parse(DB).body:
        t = n.target if isinstance(n, ast.AnnAssign) else (n.targets[0] if isinstance(n, ast.Assign) else None)
        if t is not None and getattr(t, "id", None) == name:
            return ast.literal_eval(n.value)
    raise AssertionError(name)


def test_migration_sql_on_a_legacy_sqlite_database():
    cols, post = _literal("NEW_COLUMNS"), _literal("POST_ADD")
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, captions BOOLEAN NOT NULL, lang VARCHAR(8))")
    con.executemany("INSERT INTO users VALUES (?,?,?)", [(1, 1, "en"), (2, 0, "ru")])
    for table, col, ddl in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        if col in post:
            con.execute(post[col])
    rows = {r[0]: r[1:] for r in con.execute("SELECT id, caption_style, caption_custom, results_view FROM users")}
    assert rows[1] == ("default", "", "buttons")      # existing rows get safe defaults
    assert rows[2] == ("none", "", "buttons")         # users who had captions OFF keep it off
    assert [c[1] for c in con.execute("PRAGMA table_info(users)")][-3:] == ["caption_style", "caption_custom", "results_view"]


def test_migration_is_guarded_and_wired_into_init_db():
    assert "has_table" in DB and "col in {c[\"name\"]" in DB or "get_columns" in DB
    assert "run_sync(migrate_sync)" in DB
