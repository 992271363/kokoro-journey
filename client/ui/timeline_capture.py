"""快速记录窗口：时间点、区间开始/结束、标题、留言与最近会话关联。"""
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from core import timeline as tl
from ui.mood_picker import ClearScoreButton, MoodPicker, StarRating


class TimelineCaptureDialog(QDialog):
    def __init__(self, parent=None, live_session=None):
        super().__init__(parent)
        self._live_session = live_session
        self.setWindowTitle("快速记录")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.resize(460, 580)
        self.saved_message = ""

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.combo_timeline = QComboBox()
        for row in tl.list_timelines() or [tl.ensure_default_timeline()]:
            self.combo_timeline.addItem(row["title"] or "未命名时间线", row["id"])
        form.addRow("时间线:", self.combo_timeline)

        self.combo_mode = QComboBox()
        self.combo_mode.addItem("时间节点", "marker")
        self.combo_mode.addItem("开始区间", "start")
        self.combo_mode.addItem("结束区间", "end")
        self.combo_mode.currentIndexChanged.connect(self._on_mode_changed)
        form.addRow("类型:", self.combo_mode)

        self.edit_time = QDateTimeEdit(QDateTime.currentDateTime())
        self.edit_time.setCalendarPopup(True)
        self.edit_time.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        form.addRow("时间:", self.edit_time)

        self.edit_title = QLineEdit()
        self.edit_title.setPlaceholderText("可选，例如：第一章结束")
        form.addRow("标题:", self.edit_title)

        self.edit_content = QPlainTextEdit()
        self.edit_content.setPlaceholderText("可选，记录此刻发生的事情…")
        form.addRow("留言:", self.edit_content)

        self._latest_session = tl.latest_session_id()
        self.combo_session = QComboBox()
        self.combo_session.addItem("不关联", None)
        live_index = saved_index = -1
        if self._live_session:
            minutes = max(0, self._live_session.get("runtime_seconds", 0) // 60)
            live_index = self.combo_session.count()
            self.combo_session.addItem(
                f"当前运行：{self._live_session.get('name')} "
                f"（{minutes} 分钟，保存后回填）",
                ("live", self._live_session.get("session_uid")),
            )
        if self._latest_session is not None:
            saved_index = self.combo_session.count()
            self.combo_session.addItem(
                f"最近已保存会话 #{self._latest_session}",
                ("saved", self._latest_session),
            )
        if live_index >= 0:
            self.combo_session.setCurrentIndex(live_index)
        elif saved_index >= 0:
            self.combo_session.setCurrentIndex(saved_index)
        form.addRow("关联会话:", self.combo_session)

        layout.addLayout(form)

        self._mood_section = QWidget()
        mood_layout = QVBoxLayout(self._mood_section)
        mood_layout.setContentsMargins(0, 0, 0, 0)
        mood_layout.setSpacing(4)
        mood_title = QLabel("心情")
        mood_title.setStyleSheet("font-weight: 600;")
        mood_layout.addWidget(mood_title)
        self.mood_picker = MoodPicker()
        mood_layout.addWidget(self.mood_picker)
        score_row = QHBoxLayout()
        self.stars = StarRating()
        self.stars.setEnabled(False)
        self.label_mood_score = QLabel("-- / 10")
        self.label_mood_score.setProperty("role", "muted")
        score_row.addWidget(self.stars, 1)
        score_row.addWidget(self.label_mood_score)
        self.btn_clear_score = ClearScoreButton()
        self.btn_clear_score.clicked.connect(lambda: self.stars.set_value(0.0))
        score_row.addWidget(self.btn_clear_score)
        mood_layout.addLayout(score_row)
        self.mood_picker.mood_changed.connect(self._on_mood_changed)
        self.stars.value_changed.connect(self._on_mood_score_changed)
        layout.addWidget(self._mood_section)

        self.active_hint = QLabel("")
        self.active_hint.setWordWrap(True)
        self.active_hint.setProperty("role", "muted")
        layout.addWidget(self.active_hint)

        hint = QLabel("保存后可在「时间线」页查看，并叠加对应的专注/间断时间。")
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._on_mode_changed()

    def _on_mode_changed(self):
        active = tl.active_interval()
        if active:
            self.active_hint.setText(
                f"当前进行中区间：{active.get('title') or '未命名'} "
                f"（{active['start_at'].strftime('%H:%M:%S')} 开始）")
        else:
            self.active_hint.setText("当前没有进行中的区间。")
        if self.combo_mode.currentData() == "end" and active is None:
            self.active_hint.setText("当前没有可结束的区间。")
        self._mood_section.setEnabled(self.combo_mode.currentData() == "marker")

    def _on_mood_changed(self, key: str):
        enabled = bool(key)
        self.stars.setEnabled(enabled)
        if enabled and self.stars.value() <= 0:
            self.stars.set_value(5.0)
        elif not enabled:
            self.stars.set_value(0.0)
        self._on_mood_score_changed(self.stars.value())

    def _on_mood_score_changed(self, value: float):
        self.label_mood_score.setText(
            f"{value:.1f} / 10" if value > 0 else "-- / 10")

    def _save(self):
        timeline_id = self.combo_timeline.currentData()
        if timeline_id is None:
            QMessageBox.warning(self, "保存失败", "请先选择时间线。")
            return
        at = self.edit_time.dateTime().toPython()
        title = self.edit_title.text().strip()
        content = self.edit_content.toPlainText().strip()
        choice = self.combo_session.currentData()
        session_id = None
        source_session_uid = None
        if choice:
            if choice[0] == "live":
                source_session_uid = choice[1]
            else:
                session_id = choice[1]
        mode = self.combo_mode.currentData()
        mood_type = self.mood_picker.selected_mood() if mode == "marker" else ""
        mood_score = (self.stars.value()
                      if mood_type and self.stars.value() > 0 else None)

        try:
            if mode == "marker":
                row = tl.add_marker(
                    timeline_id, at=at, title=title, content=content,
                    session_id=session_id,
                    source_session_uid=source_session_uid,
                    mood_type=mood_type or None,
                    mood_score=mood_score)
                self.saved_message = f"已记录时间节点 #{row['id']}"
            elif mode == "start":
                row = tl.start_interval(
                    timeline_id, title=title, description=content,
                    at=at, session_id=session_id,
                    source_session_uid=source_session_uid)
                self.saved_message = f"已开始区间 #{row['id']}"
            else:
                active = tl.active_interval()
                if active is None:
                    QMessageBox.warning(self, "结束失败", "当前没有进行中的区间。")
                    return
                if active["timeline_id"] != timeline_id:
                    QMessageBox.warning(
                        self, "结束失败",
                        "进行中的区间属于另一条时间线，请先切换过去。")
                    return
                tl.end_interval(active["id"], at=at)
                if title or content:
                    tl.add_marker(
                        timeline_id, at=at,
                        title=title or "区间结束", content=content,
                        session_id=session_id,
                        source_session_uid=source_session_uid)
                self.saved_message = f"已结束区间 #{active['id']}"
            self.accept()
        except tl.TimelineError as e:
            QMessageBox.warning(self, "保存失败", str(e))
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))
