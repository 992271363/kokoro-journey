"""认证生命周期测试：注册、登录、token 校验与用户删除后的失效。"""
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
from jose import jwt  # noqa: E402

_real_create_engine = sqlalchemy.create_engine
_db_path = _common.tmpfile("kokoro_auth_test_", ".db")
_test_engine = _real_create_engine(
    f"sqlite:///{_db_path}", connect_args={"check_same_thread": False}
)
sqlalchemy.create_engine = lambda *a, **k: _test_engine

from app import auth, database, main, models  # noqa: E402
from passlib.context import CryptContext  # noqa: E402

# 用 passlib 自带的 PBKDF2 替代 bcrypt：测试关注认证流程，不依赖本机 bcrypt 版本。
# 生产依赖在 backend/api/requirements.txt 中固定为 bcrypt==3.2.0。
auth.pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

client = TestClient(main.app)

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def register(username, email, password="secret123"):
    return client.post(
        "/auth/register",
        json={"username": username, "email": email, "password": password},
    )


def login(username, password="secret123"):
    return client.post(
        "/auth/token", data={"username": username, "password": password}
    )


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ---- 注册 ----
r = register("alice", "alice@example.com")
check("注册成功", r.status_code == 200)
body = r.json()
check("注册返回 id 与用户名",
      isinstance(body.get("id"), int) and body.get("username") == "alice")
check("注册响应不泄露密码哈希",
      "hashed_password" not in body and "password" not in body)

check("重复用户名返回 400",
      register("alice", "other@example.com").status_code == 400)
check("重复邮箱返回 400",
      register("alice2", "alice@example.com").status_code == 400)

# ---- 登录与 token ----
r = login("alice")
check("正确密码登录成功", r.status_code == 200)
token_body = r.json()
check("登录返回 bearer token",
      token_body.get("token_type") == "bearer"
      and isinstance(token_body.get("access_token"), str)
      and bool(token_body["access_token"]))

token = token_body["access_token"]
claims = jwt.get_unverified_claims(token)
check("token sub 为用户名", claims.get("sub") == "alice")
expires_at = datetime.fromtimestamp(claims["exp"], timezone.utc)
remaining = (expires_at - datetime.now(timezone.utc)).total_seconds()
check("token 有效期约 30 分钟", 29 * 60 <= remaining <= 31 * 60)

r = login("alice", "wrong-password")
check("错误密码返回 401", r.status_code == 401)
check("登录失败带 WWW-Authenticate",
      "Bearer" in (r.headers.get("www-authenticate") or ""))
wrong_password_detail = r.json().get("detail")

r = login("nobody")
check("不存在用户返回 401", r.status_code == 401)
check("错误密码与不存在用户提示一致",
      r.json().get("detail") == wrong_password_detail)

# ---- 受保护接口 ----
check("无 token 访问受保护接口返回 401",
      client.get("/dashboard/stats").status_code == 401)
check("有效 token 可访问受保护接口",
      client.get("/dashboard/stats", headers=bearer(token)).status_code == 200)

expired = jwt.encode(
    {"sub": "alice", "exp": datetime.now(timezone.utc) - timedelta(seconds=5)},
    auth.SECRET_KEY,
    algorithm=auth.ALGORITHM,
)
check("过期 token 返回 401",
      client.get("/dashboard/stats", headers=bearer(expired)).status_code == 401)

forged = jwt.encode(
    {"sub": "alice", "exp": datetime.now(timezone.utc) + timedelta(minutes=30)},
    "wrong-secret",
    algorithm=auth.ALGORITHM,
)
check("错误签名 token 返回 401",
      client.get("/dashboard/stats", headers=bearer(forged)).status_code == 401)
check("畸形 token 返回 401",
      client.get("/dashboard/stats", headers=bearer("not.a.jwt")).status_code == 401)

missing_sub = jwt.encode(
    {"exp": datetime.now(timezone.utc) + timedelta(minutes=30)},
    auth.SECRET_KEY,
    algorithm=auth.ALGORITHM,
)
check("缺少 sub 的 token 返回 401",
      client.get("/dashboard/stats", headers=bearer(missing_sub)).status_code == 401)

# ---- 用户删除后旧 token 立即失效 ----
check("待删除用户注册成功", register("deleted_user", "deleted@example.com").status_code == 200)
r = login("deleted_user")
check("待删除用户登录成功", r.status_code == 200)
deleted_token = r.json()["access_token"]

db = database.SessionLocal()
try:
    user = db.query(models.User).filter_by(username="deleted_user").one()
    db.delete(user)
    db.commit()
finally:
    db.close()

check("删除用户后旧 token 返回 401",
      client.get("/dashboard/stats", headers=bearer(deleted_token)).status_code == 401)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
