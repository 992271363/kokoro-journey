import os
from sqlalchemy import create_engine, text, event
from sqlalchemy.orm import sessionmaker
from db.models import Base
from util.path import get_data_dir

data_dir = get_data_dir()
os.makedirs(data_dir, exist_ok=True)
db_path = os.path.join(data_dir, "local_client.db")

DATABASE_URL = f"sqlite:///{db_path}"
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30}
)


@event.listens_for(engine, "connect")
def enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    # 多线程（监控 / 同步 / UI）同时读写同一 SQLite 文件：
    # WAL 提升并发读、busy_timeout 避免瞬时 "database is locked"，
    # synchronous=NORMAL 在 WAL 下兼顾安全与写入性能。
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# 迁移失败不再静默：记录并在启动日志中可见（打包无控制台时也便于排查）。
MIGRATION_ERRORS = []


def _column_names(conn, table: str) -> set:
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}


def _add_column(conn, table: str, column: str, ddl: str, post_sql: str = None) -> bool:
    """存量库补列：已存在则跳过；真正失败时回滚并记录，不阻断启动。"""
    try:
        if column in _column_names(conn, table):
            return True
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {ddl}"))
        if post_sql:
            conn.execute(text(post_sql))
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        msg = f"{table}.{column}: {e}"
        MIGRATION_ERRORS.append(msg)
        print(f"[Local DB][Error] 迁移失败 {msg}")
        return False


def create_db_and_tables():
    Base.metadata.create_all(bind=engine)

    with engine.connect() as conn:
        _add_column(conn, "watched_applications", "is_watched",
                    "is_watched BOOLEAN NOT NULL DEFAULT 1")

        # 分组排序列（存量分组按 id 初始化，保持原有顺序）
        _add_column(conn, "app_groups", "sort_order",
                    "sort_order INTEGER NOT NULL DEFAULT 0",
                    "UPDATE app_groups SET sort_order = id")

        # 分组颜色列（标识色）
        _add_column(conn, "app_groups", "color", "color VARCHAR")

        # 云存档：本地条目记住使用的存档位（存量库补列）
        _add_column(conn, "save_games", "server_slot", "server_slot INTEGER")

        # 云存档：显示名称与用户自定义标识符拆分（存量库补列 + 用名称回填）
        _add_column(conn, "save_games", "identifier", "identifier VARCHAR",
                    "UPDATE save_games SET identifier = name "
                    "WHERE identifier IS NULL OR identifier = ''")

        # 应用：是否用 Locale Emulator 启动（存量库补列，默认否）
        _add_column(conn, "watched_applications", "launch_with_le",
                    "launch_with_le BOOLEAN",
                    "UPDATE watched_applications SET launch_with_le = 0 "
                    "WHERE launch_with_le IS NULL")

        # 应用：用户自定义名称（存量库补列；NULL 表示未设置）
        _add_column(conn, "watched_applications", "custom_name", "custom_name VARCHAR")

    if MIGRATION_ERRORS:
        print(f"[Local DB] 共有 {len(MIGRATION_ERRORS)} 项迁移未完成，可能影响部分功能。")


def delete_database():
    if os.path.exists(db_path):
        os.remove(db_path)
        print(f"[Local DB] 已删除数据库文件: {db_path}")
