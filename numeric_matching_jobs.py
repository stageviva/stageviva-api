"""Durable, local-only profile rematching. No AI calls or research jobs."""
import time
import uuid


def setup(store):
    store.connection.execute("""CREATE TABLE IF NOT EXISTS numeric_match_refresh_jobs (
        user_id TEXT PRIMARY KEY, generation TEXT NOT NULL, status TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, priority INTEGER NOT NULL DEFAULT 0,
        not_before REAL NOT NULL DEFAULT 0, lease_until REAL,
        updated_at REAL NOT NULL, error TEXT)""")
    store.connection.commit()


def enqueue(store, user_id, *, priority=2):
    setup(store)
    store.connection.execute("""INSERT INTO numeric_match_refresh_jobs
        (user_id,generation,status,priority,updated_at) VALUES (?,?,'queued',?,?)
        ON CONFLICT(user_id) DO UPDATE SET generation=excluded.generation,status='queued',
        priority=MAX(priority,excluded.priority),attempts=0,not_before=0,lease_until=NULL,
        updated_at=excluded.updated_at,error=NULL""", (user_id, uuid.uuid4().hex, priority, time.time()))
    store.connection.commit()


def enqueue_all(store):
    users = store.connection.execute("SELECT id FROM users WHERE artist_id IS NOT NULL").fetchall()
    for user in users:
        enqueue(store, user[0], priority=0)
    return len(users)


def status(store):
    if not store.connection.execute("SELECT 1 FROM sqlite_master WHERE name='numeric_match_refresh_jobs'").fetchone():
        return {}
    return dict(store.connection.execute("SELECT status,COUNT(*) FROM numeric_match_refresh_jobs GROUP BY status").fetchall())


def user_status(store, user_id):
    if not store.career_v2_matching_enabled() or not store.connection.execute("SELECT 1 FROM sqlite_master WHERE name='numeric_match_refresh_jobs'").fetchone():
        return None
    row = store.connection.execute("SELECT status FROM numeric_match_refresh_jobs WHERE user_id=?", (user_id,)).fetchone()
    return row[0] if row else None


def process_one(store, matcher):
    if not store.career_v2_matching_enabled():
        return False
    setup(store)
    now = time.time()
    store.connection.execute("BEGIN IMMEDIATE")
    row = store.connection.execute("""SELECT * FROM numeric_match_refresh_jobs WHERE
        (status='queued' AND not_before<=?) OR (status='running' AND lease_until<?)
        ORDER BY priority DESC,updated_at LIMIT 1""", (now, now)).fetchone()
    if row:
        store.connection.execute("UPDATE numeric_match_refresh_jobs SET status='running',attempts=attempts+1,lease_until=?,updated_at=? WHERE user_id=? AND generation=?",
            (now+300, now, row["user_id"], row["generation"]))
    store.connection.commit()
    if not row:
        return False
    state, error = "complete", None
    try:
        artist = store.get_artist_for_user(row["user_id"])
        if artist:
            result = matcher(artist["id"], artist["dna"], store)
            if result.get("failed_matches"):
                raise RuntimeError("Numeric comparisons were interrupted")
        if not store.career_v2_matching_enabled():
            state = "queued"
    except Exception as exception:
        state = "queued" if row["attempts"] + 1 < 3 else "failed"
        error = type(exception).__name__  # Never store CV text or credentials.
    # A newer profile edit keeps its new generation queued. A crash leaves a
    # leased row that a later worker can resume, without re-reading the CV.
    store.connection.execute("""UPDATE numeric_match_refresh_jobs SET status=?,error=?,
        not_before=?,lease_until=NULL,updated_at=? WHERE user_id=? AND generation=?""",
        (state, error, time.time()+min(120,30*(row["attempts"]+1)) if state=='queued' else 0,
         time.time(), row["user_id"], row["generation"]))
    store.connection.commit()
    return True
