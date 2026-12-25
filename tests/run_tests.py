"""轻量测试 runner：发现 tests/test_*.py，逐个用子进程运行并汇总。

用法（在任意目录）：
    python tests/run_tests.py              # 跑全部
    python tests/run_tests.py migration    # 只跑文件名包含 migration 的

环境变量：
    KOKORO_COVERAGE=1         统计覆盖率（生成 coverage-html/ 与 coverage.xml）
    KOKORO_COVERAGE_MIN=30    可选：低于该行覆盖率则失败（默认不设门槛）
    KOKORO_COVERAGE_BRANCH_MIN=20  可选：低于该分支覆盖率则失败

不依赖 pytest；每个测试脚本自身用退出码表示结果。
"""
import glob
import json
import os
import subprocess
import sys

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_CLIENT = os.path.join(_ROOT, "client")

# 单个测试脚本的超时（秒）。可用环境变量覆盖；防止挂死的 Qt 事件循环拖垮整套。
_TIMEOUT = int(os.environ.get("KOKORO_TEST_TIMEOUT", "300"))

_COVERAGE = os.environ.get("KOKORO_COVERAGE") == "1"
_COVERAGE_MIN = os.environ.get("KOKORO_COVERAGE_MIN", "").strip()
_COVERAGE_BRANCH_MIN = os.environ.get("KOKORO_COVERAGE_BRANCH_MIN", "").strip()
_COVERAGE_SOURCE = "core,db,ui,util"
_COVERAGE_INCLUDE = "core/*,db/*,ui/*,util/*"


def discover(filters):
    tests = sorted(glob.glob(os.path.join(_HERE, "test_*.py")))
    if filters:
        tests = [t for t in tests if any(f in os.path.basename(t) for f in filters)]
    return tests


def _run_coverage_report():
    print("=" * 60, flush=True)
    print("COVERAGE 合并/生成报告", flush=True)
    combine = subprocess.run(
        [sys.executable, "-m", "coverage", "combine"], cwd=_CLIENT)
    if combine.returncode != 0:
        print("覆盖率数据合并失败", flush=True)
        return False

    report = [
        sys.executable, "-m", "coverage", "report",
        f"--include={_COVERAGE_INCLUDE}", "--skip-covered",
    ]
    if _COVERAGE_MIN:
        report.append(f"--fail-under={_COVERAGE_MIN}")
    report_ok = subprocess.run(report, cwd=_CLIENT).returncode == 0

    branch_ok = True
    if _COVERAGE_BRANCH_MIN:
        json_path = os.path.join(_ROOT, "coverage.json")
        make_json = subprocess.run(
            [sys.executable, "-m", "coverage", "json", "-o", json_path,
             f"--include={_COVERAGE_INCLUDE}"],
            cwd=_CLIENT,
        )
        branch_ok = False
        if make_json.returncode == 0:
            try:
                with open(json_path, encoding="utf-8") as f:
                    totals = json.load(f).get("totals", {})
                total = int(totals.get("num_branches", 0))
                covered = int(totals.get("covered_branches", 0))
                pct = 100.0 if total == 0 else covered * 100.0 / total
                branch_min = float(_COVERAGE_BRANCH_MIN)
                print(f"分支覆盖率 {pct:.2f}%（门槛 {branch_min:.2f}%）",
                      flush=True)
                branch_ok = pct >= branch_min
            except (OSError, ValueError, TypeError) as e:
                print(f"分支覆盖率读取失败: {e}", flush=True)

    subprocess.run(
        [sys.executable, "-m", "coverage", "html",
         "-d", os.path.join(_ROOT, "coverage-html"),
         f"--include={_COVERAGE_INCLUDE}"],
        cwd=_CLIENT,
    )
    subprocess.run(
        [sys.executable, "-m", "coverage", "xml",
         "-o", os.path.join(_ROOT, "coverage.xml"),
         f"--include={_COVERAGE_INCLUDE}"],
        cwd=_CLIENT,
    )
    return report_ok and branch_ok


def main():
    tests = discover(sys.argv[1:])
    if not tests:
        print("没有找到测试（tests/test_*.py）")
        return 1

    if _COVERAGE:
        for stale in glob.glob(os.path.join(_CLIENT, ".coverage*")):
            try:
                os.remove(stale)
            except OSError:
                pass

    passed, failed = [], []
    for test in tests:
        name = os.path.basename(test)
        print("=" * 60, flush=True)
        print(f"RUN  {name}", flush=True)
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["PYTHONIOENCODING"] = "utf-8"
        cmd = [sys.executable, test]
        if _COVERAGE:
            cmd = [sys.executable, "-m", "coverage", "run", "--branch",
                   "--parallel-mode", f"--source={_COVERAGE_SOURCE}", test]
        try:
            proc = subprocess.run(cmd, cwd=_CLIENT, env=env, timeout=_TIMEOUT)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            print(f"TIMEOUT  {name}（超过 {_TIMEOUT}s，已终止）", flush=True)
            code = -1
        (passed if code == 0 else failed).append(name)

    coverage_ok = _run_coverage_report() if _COVERAGE else True

    print("=" * 60, flush=True)
    print(f"通过 {len(passed)} / {len(tests)}", flush=True)
    for n in failed:
        print(f"  FAIL  {n}")
    if _COVERAGE and not coverage_ok:
        print("覆盖率未达到门槛或报告生成失败")
    return 0 if not failed and coverage_ok else 1


if __name__ == "__main__":
    sys.exit(main())
