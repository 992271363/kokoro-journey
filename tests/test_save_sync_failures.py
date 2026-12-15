"""云存档失败路径：commit 清理、上传读盘异常、下载流中断/缺文件。"""
import _common  # noqa: F401

import hashlib
import io
import os
import sys
import zipfile

import requests

import core.save_sync as ss

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


class Resp:
    def __init__(self, status_code=200, payload=None, content=b"", content_error=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self._content = content
        self._content_error = content_error

    def json(self):
        return self._payload

    @property
    def content(self):
        if self._content_error is not None:
            raise self._content_error
        return self._content

    def iter_content(self, n):
        for i in range(0, len(self._content), n):
            yield self._content[i:i + n]


base = _common.tmpdir("kokoro_save_failures_")
ss.RETRY_BACKOFF = (0, 0, 0)


def make_dir(name, files):
    d = os.path.join(base, name)
    os.makedirs(d, exist_ok=True)
    for rel, data in files.items():
        full = os.path.join(d, rel)
        os.makedirs(os.path.dirname(full) or d, exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
    return d


# ---- 1) commit 失败删除半成品版本 ----
updir = make_dir("commit_fail", {"a.sav": b"data"})


class CommitFail:
    def __init__(self, network=False):
        self.deleted = []
        self.network = network

    def post(self, url, **kw):
        if url.endswith("/versions"):
            return Resp(201, {"versionId": 7, "versionNumber": 1,
                              "uploadPaths": ["a.sav"]})
        if url.endswith("/files-batch"):
            return Resp(201, {"ok": True})
        if url.endswith("/commit"):
            if self.network:
                raise requests.exceptions.ConnectionError("commit down")
            return Resp(500, {"detail": "commit failed"})
        return Resp(200, {})

    def delete(self, url, **kw):
        self.deleted.append(url)
        return Resp(200, {"ok": True})


cf = CommitFail()
ss.get_session = lambda: cf
ok_up, err_up = ss.upload_game("tok", updir, "G", server_id=1, slot=1)
check("commit 失败返回失败", ok_up is False)
check("commit 失败删除版本", any(d.endswith("/versions/7") for d in cf.deleted))

cf2 = CommitFail(network=True)
ss.get_session = lambda: cf2
ok_up2, err_up2 = ss.upload_game("tok", updir, "G", server_id=1, slot=1)
check("commit 网络失败返回失败", ok_up2 is False)
check("commit 网络失败删除版本", any(d.endswith("/versions/7") for d in cf2.deleted))


# ---- 2) 上传过程中本地文件消失：清理版本、不抛异常 ----
updir2 = make_dir("vanish", {"v.sav": b"data"})
vanish_path = os.path.join(updir2, "v.sav")


class Vanish:
    def __init__(self):
        self.deleted = []

    def post(self, url, **kw):
        if url.endswith("/versions"):
            os.remove(vanish_path)
            return Resp(201, {"versionId": 8, "versionNumber": 1,
                              "uploadPaths": ["v.sav"]})
        if url.endswith("/files-batch"):
            return Resp(201, {"ok": True})
        if url.endswith("/commit"):
            return Resp(200, {"ok": True})
        return Resp(200, {})

    def delete(self, url, **kw):
        self.deleted.append(url)
        return Resp(200, {"ok": True})


vf = Vanish()
ss.get_session = lambda: vf
try:
    ok_van, err_van = ss.upload_game("tok", updir2, "G", server_id=1, slot=1)
    raised = False
except Exception:
    raised = True
    ok_van, err_van = None, None
check("本地文件消失不抛异常", raised is False and ok_van is False)
check("本地文件消失清理版本", any(d.endswith("/versions/8") for d in vf.deleted))


# ---- 3) 单文件下载流中断：清理临时目录 + 友好错误 ----
def sha(data):
    return hashlib.sha256(data).hexdigest()


dl_manifest = [{"path": "x.sav", "size": 4, "sha256": sha(b"DATA"),
                "mtimeNs": None}]


class StreamBroken:
    def get(self, url, **kw):
        if url.endswith("/files"):
            return Resp(200, payload=dl_manifest)
        if url.endswith("/files/download"):
            r = Resp(200, content=b"DA")
            def broken(_n):
                yield b"DA"
                raise requests.exceptions.ChunkedEncodingError("cut")
            r.iter_content = broken
            return r
        return Resp(200)

    def post(self, url, **kw):
        return Resp(200)


target = os.path.join(base, "dl_broken")
os.makedirs(target, exist_ok=True)
ss.get_session = lambda: StreamBroken()
ok_dl, msg_dl = ss.prepare_download("tok", 1, 1, target)
check("下载流中断返回失败", ok_dl is False)
check("下载流中断提示友好", "中断" in str(msg_dl))
check("下载流中断清理临时目录",
      not os.path.exists(target.rstrip("\\/") + ".__download_tmp__"))


# ---- 4) 批量下载响应内容中断 ----
dl_batch_manifest = [
    {"path": "a.sav", "size": 3, "sha256": sha(b"AAA"), "mtimeNs": None},
    {"path": "b.sav", "size": 3, "sha256": sha(b"BBB"), "mtimeNs": None},
]


class BatchBroken:
    def get(self, url, **kw):
        if url.endswith("/files"):
            return Resp(200, payload=dl_batch_manifest)
        return Resp(200)

    def post(self, url, **kw):
        return Resp(200, content_error=requests.exceptions.ChunkedEncodingError("cut"))


ss.get_session = lambda: BatchBroken()
ok_db, msg_db = ss.prepare_download("tok", 1, 1, target)
check("批量下载中断返回失败", ok_db is False and "中断" in str(msg_db))
check("批量下载中断清理临时目录",
      not os.path.exists(target.rstrip("\\/") + ".__download_tmp__"))


# ---- 5) 批量 zip 缺少清单文件：不能静默成功 ----
dl_two = [
    {"path": "a.sav", "size": 3, "sha256": sha(b"AAA"), "mtimeNs": None},
    {"path": "b.sav", "size": 3, "sha256": sha(b"BBB"), "mtimeNs": None},
]


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class BatchMissing:
    def get(self, url, **kw):
        if url.endswith("/files"):
            return Resp(200, payload=dl_two)
        return Resp(200)

    def post(self, url, **kw):
        return Resp(200, content=zip_bytes({"a.sav": b"AAA"}))


ss.get_session = lambda: BatchMissing()
ok_dm, msg_dm = ss.prepare_download("tok", 1, 1, target)
check("批量 zip 缺文件返回失败", ok_dm is False and "缺少文件" in str(msg_dm))
check("批量 zip 缺文件清理临时目录",
      not os.path.exists(target.rstrip("\\/") + ".__download_tmp__"))

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
