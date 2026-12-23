"""心情选择器：5+5 布局、清除、自定义占位与半星程度。"""
import _common  # noqa: F401

import sys

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.mood_picker import MOOD_TYPES, MoodPicker, StarRating

app = QApplication(sys.argv)
ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


picker = MoodPicker()
check("心情按钮已放大",
      picker._buttons["joy"].width() == 64 and picker._buttons["joy"].height() == 80)
check("星星已放大", StarRating.STAR_SIZE == 22.0)
grid = picker.layout()
positions = []
for i, (key, _label, _color) in enumerate(MOOD_TYPES):
    idx = grid.indexOf(picker._buttons[key])
    row, col, _rs, _cs = grid.getItemPosition(idx)
    positions.append((row, col))
check("心情上排 5 个",
      positions[:5] == [(0, 0), (0, 1), (0, 2), (0, 3), (0, 4)])
check("心情下排 3 个",
      positions[5:] == [(1, 0), (1, 1), (1, 2)])
_custom_pos = grid.getItemPosition(grid.indexOf(picker.custom_button))
_clear_pos = grid.getItemPosition(grid.indexOf(picker.clear_button))
check("自定义在右下第三格", _custom_pos[:2] == (1, 3))
check("清除按钮在最右侧", _clear_pos[:2] == (1, 4))
check("自定义暂不可用", not picker.custom_button.isEnabled())

changed = []
picker.mood_changed.connect(changed.append)
picker._buttons["joy"].click()
check("选中心情", picker.selected_mood() == "joy" and changed[-1] == "joy")
picker.clear_button.click()
check("清除心情", picker.selected_mood() == "" and changed[-1] == "")

stars = StarRating()
stars.resize(stars.sizeHint())
stars.show()
app.processEvents()
stars.setEnabled(False)
stars.set_value(5.0)
_step = stars.STAR_SIZE + stars.STAR_GAP
_left = stars._stars_left()
QTest.mouseClick(stars, Qt.LeftButton, Qt.NoModifier,
                 QPoint(int(_left + 6 * _step + 1), 10))
check("禁用时不可改程度", stars.value() == 5.0)

stars.setEnabled(True)
stars.set_value(1.0)
check("最低 1.0", stars.value() == 1.0)
stars.set_value(0.2)
check("低于 1 钳制", stars.value() == 1.0)
stars.set_value(10.8)
check("高于 10 钳制", stars.value() == 10.0)
stars.set_value(7.26)
check("0.5 归一 7.5", stars.value() == 7.5)
stars.set_value(7.24)
check("0.5 归一 7.0", stars.value() == 7.0)

stars.set_value(5.0)
QTest.mouseClick(stars, Qt.LeftButton, Qt.NoModifier,
                 QPoint(int(_left + 6 * _step + 1), 10))
check("第 7 颗左半边 = 6.5", stars.value() == 6.5)
QTest.mouseClick(stars, Qt.LeftButton, Qt.NoModifier,
                 QPoint(int(_left + 6 * _step + 15), 10))
check("第 7 颗右半边 = 7.0", stars.value() == 7.0)

_img = stars.grab().toImage()
check("星星可正常绘制", not _img.isNull())
stars.close()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
