import uuid
from typing import List, Optional
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, inspect, text
from sqlalchemy.orm import Session
from . import activity_rebuild, models, schemas, auth, database
from .routers import dashboard, saves, settings, analytics
from .logger import logger


def ensure_aware_dt(dt: datetime) -> datetime:
    """如果 datetime 是 naive（无时区），则假定为 UTC 并添加时区信息"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def normalize_start_time(dt: datetime) -> datetime:
    """把会话起始时间归一到 UTC 秒精度，作为幂等业务键 (summary_id, session_start_time)。

    客户端带微秒上传，而数据库列为秒精度；统一到整秒后才能稳定地做存在性判断。
    """
    dt = ensure_aware_dt(dt)
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def _lock_user_for_sync(db: Session, user_id: int) -> None:
    """串行化同一用户的同步事务，避免首次建应用/汇总时的唯一约束冲突与丢失更新。

    InnoDB REPEATABLE READ 下，认证阶段已建立旧快照；同步路径的读取也必须用
    FOR UPDATE（锁定读），否则等待锁后仍可能看不到上一个事务刚提交的数据。
    """
    db.query(models.User.id).filter(
        models.User.id == user_id
    ).with_for_update().scalar()

# ── 启动时幂等补列/补索引 ──────────────────────────────────────────────
# create_all 只会新建“缺失的表”，不会给已存在的旧表加列。历史版本新增过
# 若干列（slot / identifier / bg_*），老库缺列时任何 SELECT 都会 500。
# 这里在启动时对已知新增项做一次幂等的 ADD COLUMN / CREATE INDEX，失败仅告警。
_COLUMN_MIGRATIONS = (
    ("server_process_sessions", "session_uid",
     "ALTER TABLE server_process_sessions ADD COLUMN session_uid VARCHAR(64) NULL"),
    ("server_process_sessions", "device_id",
     "ALTER TABLE server_process_sessions ADD COLUMN device_id VARCHAR(64) NULL"),
    ("server_save_versions", "slot",
     "ALTER TABLE server_save_versions ADD COLUMN slot INT NULL"),
    ("server_save_games", "identifier",
     "ALTER TABLE server_save_games ADD COLUMN identifier VARCHAR(64) NULL"),
    ("server_watched_applications", "launch_with_le",
     "ALTER TABLE server_watched_applications ADD COLUMN launch_with_le "
     "BOOLEAN NOT NULL DEFAULT 0"),
    ("user_preferences", "bg_mode",
     "ALTER TABLE user_preferences ADD COLUMN bg_mode VARCHAR(16) NOT NULL DEFAULT 'auto'"),
    ("user_preferences", "bg_dim",
     "ALTER TABLE user_preferences ADD COLUMN bg_dim INT NULL"),
    ("user_preferences", "bg_blur",
     "ALTER TABLE user_preferences ADD COLUMN bg_blur INT NULL"),
    ("user_preferences", "bg_fit",
     "ALTER TABLE user_preferences ADD COLUMN bg_fit VARCHAR(16) NOT NULL DEFAULT 'cover'"),
)

_INDEX_MIGRATIONS = (
    ("server_save_versions", "ix_server_save_version_game_slot",
     "CREATE INDEX ix_server_save_version_game_slot "
     "ON server_save_versions (game_id, slot)"),
    ("server_save_games", "uix_server_save_game_user_identifier",
     "CREATE UNIQUE INDEX uix_server_save_game_user_identifier "
     "ON server_save_games (user_id, identifier)"),
    # 活动分析：closes 分桶 / activities 区间查询
    ("server_process_sessions", "ix_server_session_summary_end",
     "CREATE INDEX ix_server_session_summary_end "
     "ON server_process_sessions (summary_id, session_end_time)"),
    ("server_focus_activities", "ix_server_focus_activity_session_start",
     "CREATE INDEX ix_server_focus_activity_session_start "
     "ON server_focus_activities (session_id, focus_start_time)"),
    ("server_process_sessions", "uix_server_session_uid",
     "CREATE UNIQUE INDEX uix_server_session_uid "
     "ON server_process_sessions (session_uid)"),
    ("server_process_sessions", "ix_server_session_device",
     "CREATE INDEX ix_server_session_device "
     "ON server_process_sessions (device_id)"),
)

_DROP_INDEX_MIGRATIONS = (
    ("server_process_sessions", "uix_server_session_summary_start"),
)

_SESSION_UID_BACKFILL = (
    "UPDATE server_process_sessions "
    "SET session_uid = REPLACE(UUID(), '-', '') "
    "WHERE session_uid IS NULL OR session_uid = ''"
)
_SESSION_UID_BACKFILL_SQLITE = (
    "UPDATE server_process_sessions "
    "SET session_uid = lower(hex(randomblob(16))) "
    "WHERE session_uid IS NULL OR session_uid = ''"
)

# 用名称回填 identifier（SUBSTR 在 MySQL/MariaDB 与 SQLite 均可用）
_IDENTIFIER_BACKFILL = (
    "UPDATE server_save_games SET identifier = SUBSTR(name, 1, 64) "
    "WHERE identifier IS NULL OR identifier = ''"
)


def _column_names(inspector, table: str) -> set:
    try:
        return {c["name"] for c in inspector.get_columns(table)}
    except Exception:
        return set()


def _index_names(inspector, table: str) -> set:
    names = set()
    try:
        names.update(i.get("name") for i in inspector.get_indexes(table))
    except Exception:
        pass
    try:
        names.update(u.get("name") for u in inspector.get_unique_constraints(table))
    except Exception:
        pass
    return {n for n in names if n}


def ensure_schema(engine=None) -> None:
    """幂等地补齐历史新增列与索引；任何失败只告警，不阻断启动。"""
    eng = engine if engine is not None else database.engine
    try:
        inspector = inspect(eng)
        tables = set(inspector.get_table_names())
    except Exception as e:  # 数据库不可用等情况
        logger.warning(f"[ensure_schema] 无法检查数据库结构：{e}")
        return

    for table, column, ddl in _COLUMN_MIGRATIONS:
        if table not in tables or column in _column_names(inspector, table):
            continue
        try:
            with eng.begin() as conn:
                conn.execute(text(ddl))
            logger.info(f"[ensure_schema] 已补列 {table}.{column}")
        except Exception as e:
            logger.warning(f"[ensure_schema] 补列 {table}.{column} 失败：{e}")
        inspector = inspect(eng)

    # identifier 回填（仅影响空值）
    if "server_save_games" in tables and "identifier" in _column_names(
            inspector, "server_save_games"):
        try:
            with eng.begin() as conn:
                conn.execute(text(_IDENTIFIER_BACKFILL))
        except Exception as e:
            logger.warning(f"[ensure_schema] identifier 回填失败：{e}")

    if "server_process_sessions" in tables and "session_uid" in _column_names(
            inspector, "server_process_sessions"):
        try:
            backfill = (_SESSION_UID_BACKFILL_SQLITE
                        if eng.dialect.name == "sqlite" else _SESSION_UID_BACKFILL)
            with eng.begin() as conn:
                conn.execute(text(backfill))
        except Exception as e:
            logger.warning(f"[ensure_schema] session_uid 回填失败：{e}")

    for table, index, ddl in _INDEX_MIGRATIONS:
        if table not in tables or index in _index_names(inspector, table):
            continue
        try:
            with eng.begin() as conn:
                conn.execute(text(ddl))
            logger.info(f"[ensure_schema] 已补索引 {index}")
        except Exception as e:
            logger.warning(f"[ensure_schema] 补索引 {index} 失败：{e}")
        inspector = inspect(eng)

    for table, index in _DROP_INDEX_MIGRATIONS:
        if table not in tables or index not in _index_names(inspector, table):
            continue
        try:
            with eng.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} DROP INDEX {index}"))
            logger.info(f"[ensure_schema] 已删除旧索引 {index}")
        except Exception as e:
            logger.warning(f"[ensure_schema] 删除旧索引 {index} 失败：{e}")
        inspector = inspect(eng)


# 初始化数据库表
models.Base.metadata.create_all(bind=database.engine)
ensure_schema()

app = FastAPI(title="Kokoro Journey API")
app.include_router(dashboard.router)
app.include_router(saves.router)
app.include_router(settings.router)
app.include_router(analytics.router)
logger.info("后端 API 已启动。")

#智能同步接口(采用手动事务控制)
@app.post("/sync/sessions/", status_code=status.HTTP_201_CREATED, tags=["Sync"])
def sync_sessions_from_client(
    sessions_data: List[schemas.SyncProcessSession],
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
    x_device_id: Optional[str] = Header(None, alias="X-Device-Id"),
):
    if not sessions_data:
        return {"message": "无新数据需要同步。", "accepted": 0, "duplicates": 0}
    if not isinstance(x_device_id, str):
        x_device_id = None

    try:
        _lock_user_for_sync(db, current_user.id)
        affected_app_ids = set()
        accepted = 0
        duplicates = 0

        for session_dto in sessions_data:
            watched_app = db.query(models.ServerWatchedApplication).filter_by(
                user_id=current_user.id,
                uid=session_dto.uid,
            ).with_for_update().first()
            if not watched_app:
                watched_app = db.query(models.ServerWatchedApplication).filter_by(
                    user_id=current_user.id,
                    executable_path=session_dto.executable_path,
                ).with_for_update().first()

            if not watched_app:
                watched_app = models.ServerWatchedApplication(
                    owner=current_user,
                    uid=session_dto.uid,
                    executable_name=session_dto.executable_name,
                    executable_path=session_dto.executable_path,
                    launch_path=session_dto.launch_path,
                    is_watched=session_dto.is_watched,
                    is_process_path_different=session_dto.is_process_path_different,
                    is_path_exist=session_dto.is_path_exist,
                    launch_with_le=session_dto.launch_with_le,
                )
                db.add(watched_app)
                db.flush()
            elif not watched_app.uid:
                watched_app.uid = session_dto.uid

            summary = db.query(models.ServerAppUsageSummary).filter_by(
                application_id=watched_app.id
            ).with_for_update().first()
            if summary is None:
                summary = models.ServerAppUsageSummary(application=watched_app)
                db.add(summary)
                db.flush()

            start_time = normalize_start_time(session_dto.session_start_time)
            end_time = ensure_aware_dt(session_dto.session_end_time)

            session_uid = (session_dto.session_uid or "").strip()
            if not session_uid or len(session_uid) > 64:
                session_uid = uuid.uuid4().hex

            existing = db.query(models.ServerProcessSession).filter(
                models.ServerProcessSession.session_uid == session_uid
            ).with_for_update().first()
            if existing is not None:
                duplicates += 1
                continue

            existing = db.query(models.ServerProcessSession).filter(
                models.ServerProcessSession.summary_id == summary.id,
                models.ServerProcessSession.session_start_time >= start_time - timedelta(seconds=1),
                models.ServerProcessSession.session_start_time < start_time + timedelta(seconds=1),
            ).with_for_update().first()
            if existing is not None:
                if not existing.session_uid:
                    existing.session_uid = session_uid
                duplicates += 1
                continue

            new_session = models.ServerProcessSession(
                summary_id=summary.id,
                session_uid=session_uid,
                device_id=x_device_id,
                process_name=session_dto.process_name,
                session_start_time=start_time,
                session_end_time=end_time,
                total_lifetime_seconds=session_dto.total_lifetime_seconds,
                total_focus_seconds=session_dto.total_focus_seconds,
            )
            db.add(new_session)
            db.flush()

            activities_to_add = []
            for activity_data in session_dto.activities:
                activities_to_add.append(
                    models.ServerFocusActivity(
                        session_id=new_session.id,
                        window_title=activity_data.window_title,
                        focus_start_time=ensure_aware_dt(activity_data.focus_start_time),
                        focus_end_time=ensure_aware_dt(activity_data.focus_end_time),
                        focus_duration_seconds=activity_data.focus_duration_seconds,
                    )
                )
            if activities_to_add:
                db.add_all(activities_to_add)
                db.flush()

            affected_app_ids.add(watched_app.id)
            accepted += 1

        if affected_app_ids:
            activity_rebuild.rebuild_app_activity(db, sorted(affected_app_ids))

        db.commit()
        logger.info(
            f"用户 {current_user.username} 同步会话：新增 {accepted}，重复 {duplicates}。"
        )
        return {
            "message": f"成功同步了 {accepted} 个会话。",
            "accepted": accepted,
            "duplicates": duplicates,
        }

    except Exception as e:
        db.rollback()
        logger.error(f"同步过程中发生严重错误，事务已回滚: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"同步失败，服务器内部错误: {str(e)}"
        )


@app.get("/sync/sessions/", response_model=schemas.SyncPullResponse, tags=["Sync"])
def pull_sessions_from_server(
    afterId: int = 0,
    limit: int = 200,
    db: Session = Depends(database.get_db),
    current_user: models.User = Depends(auth.get_current_user),
    x_device_id: Optional[str] = Header(None, alias="X-Device-Id"),
):
    limit = max(1, min(int(limit), 500))
    base = db.query(models.ServerProcessSession).join(
        models.ServerAppUsageSummary,
        models.ServerProcessSession.summary_id == models.ServerAppUsageSummary.id,
    ).join(
        models.ServerWatchedApplication,
        models.ServerAppUsageSummary.application_id == models.ServerWatchedApplication.id,
    ).filter(models.ServerWatchedApplication.user_id == current_user.id)

    server_max_cursor = db.query(
        func.max(models.ServerProcessSession.id)
    ).join(
        models.ServerAppUsageSummary,
        models.ServerProcessSession.summary_id == models.ServerAppUsageSummary.id,
    ).join(
        models.ServerWatchedApplication,
        models.ServerAppUsageSummary.application_id == models.ServerWatchedApplication.id,
    ).filter(models.ServerWatchedApplication.user_id == current_user.id).scalar() or 0

    rows = base.filter(
        models.ServerProcessSession.id > afterId
    ).order_by(models.ServerProcessSession.id.asc()).limit(limit).all()

    sessions = []
    for row in rows:
        app = row.summary.application
        activities = sorted(
            row.activities,
            key=lambda a: (a.focus_start_time.isoformat() if a.focus_start_time else "", a.id),
        )
        sessions.append(schemas.SyncedSession(
            server_id=row.id,
            session_uid=row.session_uid or f"legacy-{row.id}",
            device_id=row.device_id,
            uid=app.uid or "",
            executable_name=app.executable_name,
            executable_path=app.executable_path,
            launch_path=app.launch_path,
            is_watched=app.is_watched,
            is_process_path_different=app.is_process_path_different,
            is_path_exist=app.is_path_exist,
            launch_with_le=app.launch_with_le,
            process_name=row.process_name,
            session_start_time=row.session_start_time,
            session_end_time=row.session_end_time,
            total_lifetime_seconds=row.total_lifetime_seconds,
            total_focus_seconds=row.total_focus_seconds,
            activities=[
                schemas.SyncFocusActivity(
                    window_title=a.window_title or "",
                    focus_start_time=a.focus_start_time,
                    focus_end_time=a.focus_end_time,
                    focus_duration_seconds=a.focus_duration_seconds,
                )
                for a in activities
            ],
        ))

    next_cursor = rows[-1].id if rows else afterId
    return schemas.SyncPullResponse(
        sessions=sessions,
        next_cursor=next_cursor,
        server_max_cursor=server_max_cursor,
        has_more=next_cursor < server_max_cursor,
    )


#每日统计同步接口
@app.post("/sync/daily/", status_code=status.HTTP_201_CREATED, tags=["Sync"])
def sync_daily_from_client(
    daily_data: List[schemas.SyncAppDailyUsage],
    current_user: models.User = Depends(auth.get_current_user),
):
    if not daily_data:
        return {"message": "无每日数据需要同步。"}
    logger.info(
        f"用户 {current_user.username} 上传了 {len(daily_data)} 条每日统计；"
        "服务端已改为按会话重算，忽略客户端数值。"
    )
    return {"message": "每日统计已由会话数据自动重算。"}


# 为客户端程序提供获取令牌的API
@app.post("/auth/token", response_model=dict, tags=["API Authentication"])
def login_for_access_token(form_data: OAuth2PasswordRequestForm = Depends(),
                           db: Session = Depends(database.get_db),
                           x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    user = auth.authenticate_user(db, form_data.username, form_data.password)
    if not user:
        logger.warning(f"登录失败: 用户名或密码不正确 (username={form_data.username})")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码不正确",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token = auth.create_access_token(data={"sub": user.username})
    refresh_token = auth.issue_refresh_token(db, user.id, x_device_id)
    logger.info(f"用户 {user.username} 登录成功。")
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


@app.post("/auth/refresh", response_model=dict, tags=["API Authentication"])
def refresh_access_token(payload: dict,
                         db: Session = Depends(database.get_db),
                         x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    raw = payload.get("refresh_token") if isinstance(payload, dict) else None
    result = auth.validate_refresh_token(db, raw)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录已过期，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    row, user = result
    access_token, refresh_token = auth.rotate_refresh_token(db, row, user, x_device_id)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


@app.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["API Authentication"])
def logout_device(payload: dict = None,
                  current_user: models.User = Depends(auth.get_current_user),
                  db: Session = Depends(database.get_db),
                  x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    raw = payload.get("refresh_token") if isinstance(payload, dict) else None
    auth.revoke_device_tokens(db, current_user.id, x_device_id, raw)
    return None

# 用户注册API
@app.post("/auth/register", response_model=schemas.User, tags=["API Authentication"])
def register_user(user_create: schemas.UserCreate, db: Session = Depends(database.get_db)):
    db_user = db.query(models.User).filter(models.User.username == user_create.username).first()
    if db_user:
        logger.warning(f"注册失败: 用户名已存在 (username={user_create.username})")
        raise HTTPException(status_code=400, detail="用户名已存在")
    
    new_user = auth.create_user(db=db, user=user_create)
    logger.info(f"新用户注册成功: {new_user.username}")
    return new_user
