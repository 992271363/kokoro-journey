"""快速记录窗口：非模态、无主窗口父级、单实例复用。"""
import _common  # noqa: F401

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from ui.window import Mywindow

_common.patch_heavy(Mywindow)
_common.ensure_db()

app = QApplication(sys.argv)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


import ui.timeline_capture as capture_module


class FakeCaptureDialog(QDialog):
    instances = []

    def __init__(self, parent=None, live_session=None):
        super().__init__(parent)
        self.parent_arg = parent
        self.shown = False
        self.saved_message = "已记录"
        FakeCaptureDialog.instances.append(self)

    def show(self):
        self.shown = True
        super().show()


capture_module.TimelineCaptureDialog = FakeCaptureDialog

win = Mywindow()
win.show()
app.processEvents()

win._open_quick_capture()
app.processEvents()
check("快速记录已创建", len(FakeCaptureDialog.instances) == 1)
first = FakeCaptureDialog.instances[0]
check("快速记录不挂主窗口", first.parent_arg is None)
check("快速记录非阻塞显示", first.shown and win._capture_dialog is first)
check("快速记录不是模态", first.windowModality() == Qt.NonModal)

win._open_quick_capture()
check("重复打开复用同一窗口", len(FakeCaptureDialog.instances) == 1)

first.accept()
app.processEvents()
check("关闭后清理引用", win._capture_dialog is None)

win._open_quick_capture()
app.processEvents()
check("关闭后可再次打开", len(FakeCaptureDialog.instances) == 2)
FakeCaptureDialog.instances[-1].reject()
app.processEvents()

win.close()
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
