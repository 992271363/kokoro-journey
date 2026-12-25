"""刷新令牌生命周期：登录签发、轮换、重放吊销、登出仅吊销当前设备。"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_API = Path(__file__).resolve().parents[1] / "api"
sys.path.insert(0, str(BACKEND_API))

import _common  # noqa: E402

os.environ.setdefault("SECRET_KEY", "test-secret-key")

import sqlalchemy  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from passlib.context import CryptContext  # noqa: E402

_real_create_engine = sqlalchemy.create_engine
_db_path = _common.tmpfile("kokoro_refresh_test_", ".db")
_test_engine = _real_create_engine(
    f"sqlite:///{_db_path}", connect_args={"check_same_thread": False}
)
sqlalchemy.create_engine = lambda *a, **k: _test_engine

from app import auth, database, main, models  # noqa: E402

auth.pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

client = TestClient(main.app)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def register(username, email):
    return client.post("/auth/register", json={
        "username": username, "email": email, "password": "secret123"})


def login(username, device_id=None):
    headers = {"X-Device-Id": device_id} if device_id else {}
    return client.post("/auth/token", data={
        "username": username, "password": "secret123"}, headers=headers)


def refresh(raw, device_id=None):
    headers = {"X-Device-Id": device_id} if device_id else {}
    return client.post("/auth/refresh", json={"refresh_token": raw}, headers=headers)


def active_count(user_id):
    db = database.SessionLocal()
    try:
        return db.query(models.RefreshToken).filter_by(
            user_id=user_id, revoked_at=None).count()
    finally:
        db.close()


register("bob", "bob@example.com")
r = login("bob", "device-A")
check("登录返回 access + refresh",
      r.status_code == 200 and bool(r.json().get("access_token"))
      and bool(r.json().get("refresh_token")))
refresh_a = r.json()["refresh_token"]
access_a = r.json()["access_token"]
check("access token 仍为 30 分钟",
      29 * 60 <= (datetime.fromtimestamp(
          __import__("jose").jwt.get_unverified_claims(access_a)["exp"],
          timezone.utc) - datetime.now(timezone.utc)).total_seconds() <= 31 * 60)

db = database.SessionLocal()
try:
    bob = db.query(models.User).filter_by(username="bob").one()
    bob_id = bob.id
    stored = db.query(models.RefreshToken).filter_by(user_id=bob_id).one()
    check("refresh 只存哈希", stored.token_hash != refresh_a
          and len(stored.token_hash) == 64)
    check("refresh 有效期 30 天",
          29 <= (stored.expires_at - datetime.now(timezone.utc).replace(tzinfo=None)).days <= 30)
finally:
    db.close()

r2 = refresh(refresh_a, "device-A")
check("刷新成功返回新令牌对",
      r2.status_code == 200
      and bool(r2.json().get("access_token"))
      and bool(r2.json().get("refresh_token")))
refresh_b = r2.json()["refresh_token"]
check("刷新后轮换：旧 refresh 作废", active_count(bob_id) == 1)

# 重放旧 refresh 会吊销该用户所有活动 refresh
login("bob", "device-B")
check("重放前两个设备各一条", active_count(bob_id) == 2)
check("重放已轮换的 refresh 被拒", refresh(refresh_a, "device-A").status_code == 401)
check("重放检测吊销全部活动 refresh", active_count(bob_id) == 0)

# 登出只吊销当前设备
r3 = login("bob", "device-A")
refresh_c = r3.json()["refresh_token"]
r4 = login("bob", "device-B")
refresh_d = r4.json()["refresh_token"]
check("两设备各一条", active_count(bob_id) == 2)
out = client.post("/auth/logout", json={"refresh_token": refresh_c},
                  headers={"Authorization": f"Bearer {r3.json()['access_token']}",
                           "X-Device-Id": "device-A"})
check("登出返回 204", out.status_code == 204)
check("当前设备 refresh 已吊销", refresh(refresh_c, "device-A").status_code == 401)
check("另一设备 refresh 仍有效", refresh(refresh_d, "device-B").status_code == 200)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
