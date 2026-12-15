"""统计边界：跨午夜裁剪、重叠并集、legacy 回退、周期聚合与明细。"""
import _common  # noqa: F401

import datetime
import sys

from db.database import SessionLocal
from db.models import AppDailyUsage, AppUsageSummary, FocusActivity, ProcessSession, WatchedApplication
from util.path import normalize_exe_path

import core.stats as stats

ok = True
_common.ensure_db()


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def dt(day, hour=0, minute=0, second=0):
    return datetime.datetime(2026, 3, day, hour, minute, second)


db = SessionLocal()
try:
    def app(name):
        w = WatchedApplication(
            uid=f"stats-{name}",
            executable_name=f"{name}.exe",
            executable_path=normalize_exe_path(f"c:/stats/{name}.exe"),
        )
        db.add(w)
        db.flush()
        db.add(AppUsageSummary(application_id=w.id))
        db.flush()
        return w

    a = app("A")
    b = app("B")
    c = app("C")
    summaries = {
        w.id: db.query(AppUsageSummary).filter_by(application_id=w.id).one()
        for w in (a, b, c)
    }

    def session(w, start, end, lifetime, focus, activities):
        s = ProcessSession(
            summary_id=summaries[w.id].id,
            process_name=w.executable_name,
            session_start_time=start,
            session_end_time=end,
            total_lifetime_seconds=lifetime,
            total_focus_seconds=focus,
        )
        db.add(s)
        db.flush()
        for fs, fe in activities:
            db.add(FocusActivity(
                session_id=s.id, window_title="w",
                focus_start_time=fs, focus_end_time=fe,
                focus_duration_seconds=int((fe - fs).total_seconds()),
            ))
        return s

    # A 跨午夜；B 与 A 的次日部分重叠；C 在同一天独立。
    session(a, dt(1, 23, 30), dt(2, 0, 30), 3600, 2700,
            [(dt(1, 23, 30), dt(2, 0, 15))])
    session(b, dt(2, 0, 15), dt(2, 0, 45), 1800, 1800,
            [(dt(2, 0, 15), dt(2, 0, 45))])
    session(c, dt(1, 10, 0), dt(1, 11, 0), 3600, 1800,
            [(dt(1, 10, 0), dt(1, 10, 30))])

    # legacy 只有汇总、没有会话明细的日期
    db.add(AppDailyUsage(application_id=a.id, date=datetime.date(2026, 2, 28),
                         lifetime_seconds=999, focus_seconds=888))
    # 明细函数使用的日汇总
    db.add(AppDailyUsage(application_id=a.id, date=datetime.date(2026, 3, 2),
                         lifetime_seconds=2700, focus_seconds=2700))
    db.add(AppDailyUsage(application_id=b.id, date=datetime.date(2026, 3, 2),
                         lifetime_seconds=1800, focus_seconds=1800))
    db.add(AppDailyUsage(application_id=c.id, date=datetime.date(2026, 3, 1),
                         lifetime_seconds=3600, focus_seconds=1800))
    db.add(AppDailyUsage(application_id=c.id, date=datetime.date(2026, 3, 2),
                         lifetime_seconds=0, focus_seconds=0))
    db.commit()
finally:
    db.close()

stats.clear_distinct_cache()
daily = stats.get_daily_distinct_totals()
check("legacy 日期保留汇总", daily.get(datetime.date(2026, 2, 28)) == (888, 999))
check("跨午夜: 3/1 焦点并集", daily.get(datetime.date(2026, 3, 1)) == (3600, 5400))
check("跨午夜: 3/2 焦点并集", daily.get(datetime.date(2026, 3, 2)) == (2700, 2700))
check("重叠会话只算并集", daily[datetime.date(2026, 3, 2)][1] == 2700)

check("_union_seconds 重叠/包含/相接", stats._union_seconds([
    (dt(1, 10, 0), dt(1, 10, 20)),
    (dt(1, 10, 15), dt(1, 10, 25)),
    (dt(1, 10, 18), dt(1, 10, 19)),
    (dt(1, 10, 25), dt(1, 10, 30)),
]) == 1800)
check("_union_seconds 空区间", stats._union_seconds([]) == 0)
check("_union_seconds 逆序区间忽略", stats._union_seconds(
    [(dt(1, 10, 20), dt(1, 10, 10))]) == 0)

weekly = stats.get_weekly_stats()
weekly_total = (sum(x.total_focus_seconds for x in weekly),
                sum(x.total_lifetime_seconds for x in weekly))
check("周聚合等于按日总和", weekly_total == (3600 + 2700 + 888, 5400 + 2700 + 999))

monthly = stats.get_monthly_stats()
by_month = {x.key: (x.total_focus_seconds, x.total_lifetime_seconds) for x in monthly}
check("月聚合: 2 月 legacy", by_month.get("2026-02") == (888, 999))
check("月聚合: 3 月跨日总和", by_month.get("2026-03") == (6300, 8100))

all_days = stats.get_all_daily_stats()
check("历史日统计按日期排序", [x.key for x in all_days] == [
    "2026-02-28", "2026-03-01", "2026-03-02"])

recent = stats.get_recent_daily_stats()
check("最近 30 天含空白日", len(recent) == 30)
check("最近 30 天以今天结尾", recent[-1].key == datetime.date.today().strftime("%Y-%m-%d"))

# 明细来自 AppDailyUsage；零值应用被过滤
detail = stats.get_daily_detail("2026-03-02")
detail_map = {x.app_name: (x.focus_seconds, x.lifetime_seconds) for x in detail}
check("日明细: A/B 合计", detail_map.get("A") == (2700, 2700)
      and detail_map.get("B") == (1800, 1800))
check("日明细: 零值应用过滤", "C" not in detail_map)

week_key = stats._iso_week_key(datetime.date(2026, 3, 2))[0]
week_detail = {x.app_name: (x.focus_seconds, x.lifetime_seconds)
               for x in stats.get_weekly_detail(week_key)}
check("周明细: 只含本周", week_detail.get("A") == (2700, 2700)
      and week_detail.get("B") == (1800, 1800))

month_detail = {x.app_name: (x.focus_seconds, x.lifetime_seconds)
                for x in stats.get_monthly_detail("2026-03")}
check("月明细: 合并整月", month_detail.get("C") == (1800, 3600))

# 缓存失效后能看到新数据
db = SessionLocal()
try:
    w = db.query(WatchedApplication).filter_by(executable_path=normalize_exe_path(
        "c:/stats/A.exe")).one()
    s = db.query(AppUsageSummary).filter_by(application_id=w.id).one()
    db.add(ProcessSession(
        summary_id=s.id, process_name=w.executable_name,
        session_start_time=dt(3, 9, 0), session_end_time=dt(3, 9, 10),
        total_lifetime_seconds=600, total_focus_seconds=0,
    ))
    db.commit()
finally:
    db.close()
check("缓存未失效前仍返回旧值",
      datetime.date(2026, 3, 3) not in stats.get_daily_distinct_totals())
stats.clear_distinct_cache()
check("清缓存后看到新会话",
      stats.get_daily_distinct_totals().get(datetime.date(2026, 3, 3)) == (0, 600))
check("force 绕过缓存", stats.get_daily_distinct_totals(force=True) ==
      stats.get_daily_distinct_totals())

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
