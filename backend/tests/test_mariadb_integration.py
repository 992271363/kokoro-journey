"""真实 MariaDB 集成测试：认证、幂等同步、事务回滚与并发锁。

默认跳过；CI 通过 KOKORO_MARIADB_TEST=1 启用。
测试库名必须包含 test，避免误删正式库。
"""
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_API = Path(__file__).resolve().parents[1] / "api"
sys.path.insert(0, str(BACKEND_API))

import _common  # noqa: E402

if os.getenv("KOKORO_MARIADB_TEST") != "1":
    print("SKIP MariaDB integration (KOKORO_MARIADB_TEST != 1)")
    sys.exit(0)

_db_name = os.getenv("DATABASE_NAME", "kokoro_test")
if "test" not in _db_name.lower():
    print(f"REFUSE: DATABASE_NAME={_db_name!r} 不含 'test'，拒绝清库")
    sys.exit(2)

os.environ["DATABASE_NAME"] = _db_name
os.environ.setdefault("DATABASE_HOSTNAME", "127.0.0.1")
os.environ.setdefault("DATABASE_PORT", "3306")
os.environ.setdefault("DATABASE_USER", "kokoro")
os.environ.setdefault("DATABASE_PASSWORD", "kokoro")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402
from passlib.context import CryptContext  # noqa: E402
from sqlalchemy import inspect  # noqa: E402

from app import auth, database, main, models  # noqa: E402

# 测试关注数据库/并发，不依赖本机 bcrypt 版本；生产依赖固定 bcrypt==3.2.0。
auth.pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

client = TestClient(main.app)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def register(username, email):
    return client.post("/auth/register", json={
        "username": username,
        "email": email,
        "password": "secret123",
    })


def login(username):
    return client.post("/auth/token", data={
        "username": username,
        "password": "secret123",
    })


def session_payload(uid, path, start, focus=30, lifetime=60):
    end = start + timedelta(seconds=lifetime)
    return {
        "uid": uid,
        "executableName": "maria.exe",
        "executablePath": path,
        "launchPath": path,
        "processName": "maria.exe",
        "sessionStartTime": start.isoformat(),
        "sessionEndTime": end.isoformat(),
        "totalLifetimeSeconds": lifetime,
        "totalFocusSeconds": focus,
        "activities": [{
            "windowTitle": "window",
            "focusStartTime": start.isoformat(),
            "focusEndTime": end.isoformat(),
            "focusDurationSeconds": focus,
        }],
    }


def post_sessions(token, payloads):
    return client.post("/sync/sessions/", json=payloads, headers=bearer(token))


def stats_for(uid):
    db = database.SessionLocal()
    try:
        app = db.query(models.ServerWatchedApplication).filter_by(uid=uid).first()
        if app is None:
            return None
        summary = db.query(models.ServerAppUsageSummary).filter_by(
            application_id=app.id).first()
        sessions = db.query(models.ServerProcessSession).filter_by(
            summary_id=summary.id).count() if summary else 0
        return {
            "apps": 1,
            "sessions": sessions,
            "focus": summary.total_focus_time_seconds if summary else 0,
            "lifetime": summary.total_lifetime_seconds if summary else 0,
        }
    finally:
        db.close()


def reset_schema():
    models.Base.metadata.drop_all(bind=database.engine)
    models.Base.metadata.create_all(bind=database.engine)
    main.ensure_schema()
    main.ensure_schema()


# ---- 建表与 ensure_schema 幂等 ----
reset_schema()
columns = {c["name"] for c in inspect(database.engine).get_columns(
    "server_watched_applications")}
check("ensure_schema 可重复执行且列存在",
      "launch_with_le" in columns)

# ---- MariaDB 上的认证流程 ----
check("MariaDB 注册成功", register("maria_user", "maria@example.com").status_code == 200)
r = login("maria_user")
check("MariaDB 登录成功", r.status_code == 200)
token = r.json().get("access_token", "")
check("MariaDB 返回 token", bool(token))

# ---- 同步幂等 ----
t0 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
idem_uid = "maria-idem"
idem_payload = session_payload(idem_uid, r"c:\maria\idem.exe", t0)
r1 = post_sessions(token, [idem_payload])
r2 = post_sessions(token, [idem_payload])
check("重复同步均返回 201",
      r1.status_code == 201 and r2.status_code == 201)
idem = stats_for(idem_uid)
check("重复同步只落 1 个应用/1 个会话",
      idem is not None and idem["apps"] == 1 and idem["sessions"] == 1)
check("重复同步 summary 只累计一次",
      idem is not None and idem["focus"] == 30 and idem["lifetime"] == 60)

# ---- 批量中途失败：整个事务回滚 ----
rollback_uid_a = "maria-rollback-a"
rollback_uid_b = "maria-rollback-b"
bad_start = datetime(2026, 2, 1, 11, 0, tzinfo=timezone.utc)
rollback_payload = [
    session_payload(rollback_uid_a, r"c:\maria\rollback-a.exe",
                    datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)),
    session_payload(rollback_uid_b, r"c:\maria\rollback-b.exe", bad_start),
]
_orig_normalize = main.normalize_start_time


def _fail_second(dt):
    normalized = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    if normalized.astimezone(timezone.utc) == bad_start:
        raise RuntimeError("forced rollback")
    return _orig_normalize(dt)


main.normalize_start_time = _fail_second
try:
    r = post_sessions(token, rollback_payload)
finally:
    main.normalize_start_time = _orig_normalize
check("批量中途失败返回 500", r.status_code == 500)
check("回滚后不留下第一个应用", stats_for(rollback_uid_a) is None)
check("回滚后不留下第二个应用", stats_for(rollback_uid_b) is None)

# ---- 并发：同一应用同一会话 ----
same_uid = "maria-concurrent-same"
same_payload = session_payload(same_uid, r"c:\maria\same.exe", t0)
workers = 6
barrier = threading.Barrier(workers)


def _post_same(_):
    barrier.wait()
    with TestClient(main.app) as c:
        return c.post("/sync/sessions/", json=[same_payload], headers=bearer(token))


with ThreadPoolExecutor(max_workers=workers) as pool:
    same_results = list(pool.map(_post_same, range(workers)))
check("并发同会话全部返回 201",
      all(r.status_code == 201 for r in same_results))
same = stats_for(same_uid)
check("并发同会话只落 1 个应用/1 个会话",
      same is not None and same["apps"] == 1 and same["sessions"] == 1)
check("并发同会话 summary 只累计一次",
      same is not None and same["focus"] == 30 and same["lifetime"] == 60)

# ---- 并发：同一应用不同会话，summary 不丢更新 ----
diff_uid = "maria-concurrent-diff"
diff_payloads = [
    session_payload(
        diff_uid,
        r"c:\maria\diff.exe",
        datetime(2026, 3, 1, 10, i, tzinfo=timezone.utc),
        focus=10,
        lifetime=60,
    )
    for i in range(workers)
]
diff_barrier = threading.Barrier(workers)


def _post_diff(payload):
    diff_barrier.wait()
    with TestClient(main.app) as c:
        return c.post("/sync/sessions/", json=[payload], headers=bearer(token))


with ThreadPoolExecutor(max_workers=workers) as pool:
    diff_results = list(pool.map(_post_diff, diff_payloads))
check("并发不同会话全部返回 201",
      all(r.status_code == 201 for r in diff_results))
diff = stats_for(diff_uid)
check("并发不同会话落 6 个会话",
      diff is not None and diff["apps"] == 1 and diff["sessions"] == workers)
check("并发不同会话 summary 总计准确",
      diff is not None
      and diff["focus"] == workers * 10
      and diff["lifetime"] == workers * 60)

# ---- 并发 daily upsert：唯一约束不触发 500 ----
daily_uid = diff_uid
daily_payload = {
    "uid": daily_uid,
    "date": "2026-03-01",
    "lifetimeSeconds": 3600,
    "focusSeconds": 1800,
}
daily_barrier = threading.Barrier(workers)


def _post_daily(_):
    daily_barrier.wait()
    with TestClient(main.app) as c:
        return c.post("/sync/daily/", json=[daily_payload], headers=bearer(token))


with ThreadPoolExecutor(max_workers=workers) as pool:
    daily_results = list(pool.map(_post_daily, range(workers)))
check("并发 daily upsert 全部返回 201",
      all(r.status_code == 201 for r in daily_results))

db = database.SessionLocal()
try:
    app = db.query(models.ServerWatchedApplication).filter_by(uid=daily_uid).first()
    daily = db.query(models.ServerAppDailyUsage).filter_by(
        application_id=app.id, date=datetime(2026, 3, 1).date()).all()
finally:
    db.close()
check("并发 daily upsert 只保留 1 行且值正确",
      len(daily) == 1
      and daily[0].lifetime_seconds == 3600
      and daily[0].focus_seconds == 1800)

# ---- 同一批次内重复 daily：仍然只保留 1 行 ----
batch_date = "2026-03-02"
r = client.post("/sync/daily/", json=[
    {"uid": daily_uid, "date": batch_date,
     "lifetimeSeconds": 100, "focusSeconds": 50},
    {"uid": daily_uid, "date": batch_date,
     "lifetimeSeconds": 200, "focusSeconds": 100},
], headers=bearer(token))
check("同一批次重复 daily 返回 201", r.status_code == 201)

db = database.SessionLocal()
try:
    app = db.query(models.ServerWatchedApplication).filter_by(uid=daily_uid).first()
    batch_rows = db.query(models.ServerAppDailyUsage).filter_by(
        application_id=app.id, date=datetime(2026, 3, 2).date()).all()
finally:
    db.close()
check("同一批次重复 daily 只保留 1 行且以最后一条为准",
      len(batch_rows) == 1
      and batch_rows[0].lifetime_seconds == 200
      and batch_rows[0].focus_seconds == 100)

models.Base.metadata.drop_all(bind=database.engine)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
