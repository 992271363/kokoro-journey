"""时间线页面：时间线列表、区间栈、节点与专注数据只读详情。"""
import datetime

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import timeline as tl
from ui.mood_picker import ClearScoreButton, MoodPicker, StarRating, mood_label
from util.format import format_seconds_to_text


def _qdt(value: datetime.datetime) -> QDateTime:
    return QDateTime(value.year, value.month, value.day,
                     value.hour, value.minute, value.second)


def _fmt_time(value):
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else "--"


def _fmt_duration(seconds) -> str:
    return format_seconds_to_text(max(0, int(seconds or 0)))


def _entry_title(data: dict) -> str:
    title = (data.get("title") or "").strip()
    if title:
        return title
    content = (data.get("content") or data.get("description") or "").strip()
    if content:
        return content.splitlines()[0][:40]
    return "（无标题）"


class MarkerDialog(QDialog):
    def __init__(self, parent, timeline_id: int, marker: dict = None):
        super().__init__(parent)
        self._timeline_id = timeline_id
        self._marker = marker
        self.setWindowTitle("编辑节点" if marker else "添加节点")
        self.resize(430, 560)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.edit_time = QDateTimeEdit()
        self.edit_time.setCalendarPopup(True)
        self.edit_time.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.edit_time.setDateTime(_qdt(
            marker["occurred_at"] if marker else datetime.datetime.now()))
        form.addRow("发生时间:", self.edit_time)

        self.edit_title = QLineEdit(marker.get("title") if marker else "")
        self.edit_title.setPlaceholderText("可选，例如：第一章结束")
        form.addRow("标题:", self.edit_title)

        self.edit_content = QPlainTextEdit()
        self.edit_content.setPlaceholderText("可选，记录此刻发生的事情…")
        if marker and marker.get("content"):
            self.edit_content.setPlainText(marker["content"])
        form.addRow("留言:", self.edit_content)

        self._latest_session = tl.latest_session_id()
        self.check_session = QCheckBox("关联最近的已保存会话")
        self.check_session.setEnabled(self._latest_session is not None)
        self.check_session.setChecked(
            bool(marker and marker.get("session_id")) if marker else bool(self._latest_session)
        )
        if marker and marker.get("session_id"):
            self.check_session.setText(f"关联会话 #{marker['session_id']}")
        elif self._latest_session is not None:
            self.check_session.setText(f"关联最近会话 #{self._latest_session}")
        form.addRow(self.check_session)

        layout.addLayout(form)

        mood_title = QLabel("心情")
        mood_title.setStyleSheet("font-weight: 600;")
        layout.addWidget(mood_title)
        self.mood_picker = MoodPicker()
        layout.addWidget(self.mood_picker)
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
        layout.addLayout(score_row)
        self.mood_picker.mood_changed.connect(self._on_mood_changed)
        self.stars.value_changed.connect(self._on_mood_score_changed)

        if marker and marker.get("mood_type"):
            self.mood_picker.set_selected(marker["mood_type"])
            self.stars.setEnabled(True)
            self.stars.set_value(marker.get("mood_score") or 5.0)
        self._on_mood_score_changed(self.stars.value())

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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
        at = self.edit_time.dateTime().toPython()
        session_id = None
        if self.check_session.isChecked():
            session_id = (self._marker or {}).get("session_id") or self._latest_session
        elif self._marker is not None:
            session_id = 0
        mood_type = self.mood_picker.selected_mood()
        mood_score = (self.stars.value()
                      if mood_type and self.stars.value() > 0 else None)
        try:
            if self._marker:
                tl.update_marker(
                    self._marker["id"],
                    at=at,
                    title=self.edit_title.text(),
                    content=self.edit_content.toPlainText(),
                    session_id=session_id,
                    mood_type=mood_type,
                    mood_score=mood_score,
                )
            else:
                tl.add_marker(
                    self._timeline_id,
                    at=at,
                    title=self.edit_title.text(),
                    content=self.edit_content.toPlainText(),
                    session_id=session_id,
                    mood_type=mood_type or None,
                    mood_score=mood_score,
                )
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))


class IntervalDialog(QDialog):
    def __init__(self, parent, timeline_id: int, interval: dict = None):
        super().__init__(parent)
        self._timeline_id = timeline_id
        self._interval = interval
        self.setWindowTitle("编辑区间" if interval else "开始区间")
        self.resize(430, 310)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.edit_start = QDateTimeEdit()
        self.edit_start.setCalendarPopup(True)
        self.edit_start.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.edit_start.setDateTime(_qdt(
            interval["start_at"] if interval else datetime.datetime.now()))
        form.addRow("开始时间:", self.edit_start)

        self.edit_title = QLineEdit(interval.get("title") if interval else "")
        self.edit_title.setPlaceholderText("可选，例如：第一章")
        form.addRow("标题:", self.edit_title)

        self.edit_description = QPlainTextEdit()
        self.edit_description.setPlaceholderText("可选，区间描述…")
        if interval and interval.get("description"):
            self.edit_description.setPlainText(interval["description"])
        form.addRow("描述:", self.edit_description)

        self._latest_session = tl.latest_session_id()
        self.check_session = QCheckBox("关联最近的已保存会话")
        self.check_session.setEnabled(self._latest_session is not None)
        self.check_session.setChecked(
            bool(interval and interval.get("session_id")) if interval else bool(self._latest_session)
        )
        if self._latest_session is not None and not (interval and interval.get("session_id")):
            self.check_session.setText(f"关联最近会话 #{self._latest_session}")
        form.addRow(self.check_session)

        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self):
        start = self.edit_start.dateTime().toPython()
        session_id = self._latest_session if self.check_session.isChecked() else None
        try:
            if self._interval:
                tl.update_interval(
                    self._interval["id"],
                    title=self.edit_title.text(),
                    description=self.edit_description.toPlainText(),
                    start_at=start,
                )
            else:
                tl.start_interval(
                    self._timeline_id,
                    title=self.edit_title.text(),
                    description=self.edit_description.toPlainText(),
                    at=start,
                    session_id=session_id,
                )
            self.accept()
        except tl.TimelineError as e:
            QMessageBox.warning(self, "区间冲突", str(e))
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))


class TimelinePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_id = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 24)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("时间线")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        header.addWidget(title)
        header.addStretch()
        self.btn_new_timeline = QPushButton("新建时间线")
        self.btn_del_timeline = QPushButton("删除时间线")
        header.addWidget(self.btn_new_timeline)
        header.addWidget(self.btn_del_timeline)
        root.addLayout(header)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        self.list_timelines = QListWidget()
        left_layout.addWidget(self.list_timelines)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(8)

        actions = QHBoxLayout()
        self.btn_add_marker = QPushButton("添加节点")
        self.btn_start_interval = QPushButton("开始区间")
        self.btn_end_interval = QPushButton("结束区间")
        self.btn_edit = QPushButton("编辑")
        self.btn_delete = QPushButton("删除")
        self.btn_link_session = QPushButton("关联最近会话")
        for button in (self.btn_add_marker, self.btn_start_interval,
                       self.btn_end_interval, self.btn_edit,
                       self.btn_delete, self.btn_link_session):
            actions.addWidget(button)
        actions.addStretch()
        right_layout.addLayout(actions)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["时间", "类型", "标题", "时长"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        right_layout.addWidget(self.tree, 1)

        self.detail = QLabel("选择一个节点或区间查看详情。")
        self.detail.setWordWrap(True)
        self.detail.setProperty("role", "muted")
        right_layout.addWidget(self.detail)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([190, 700])

        self.btn_new_timeline.clicked.connect(self._new_timeline)
        self.btn_del_timeline.clicked.connect(self._delete_timeline)
        self.list_timelines.currentItemChanged.connect(self._on_timeline_changed)
        self.btn_add_marker.clicked.connect(self._add_marker)
        self.btn_start_interval.clicked.connect(self._start_interval)
        self.btn_end_interval.clicked.connect(self._end_interval)
        self.btn_edit.clicked.connect(self._edit_selected)
        self.btn_delete.clicked.connect(self._delete_selected)
        self.btn_link_session.clicked.connect(self._link_recent_session)
        self.tree.currentItemChanged.connect(self._on_tree_selection)

        self.reload()

    def reload(self, select_id=None):
        rows = tl.list_timelines()
        if not rows:
            default = tl.ensure_default_timeline()
            rows = [default]
        current = select_id or self._current_id
        self.list_timelines.blockSignals(True)
        self.list_timelines.clear()
        target_row = 0
        for i, row in enumerate(rows):
            item = QListWidgetItem(row["title"] or "未命名时间线")
            item.setData(Qt.UserRole, row)
            self.list_timelines.addItem(item)
            if row["id"] == current:
                target_row = i
        self.list_timelines.setCurrentRow(target_row)
        self.list_timelines.blockSignals(False)
        self._current_id = rows[target_row]["id"]
        self._refresh_entries()

    def _on_timeline_changed(self, current, _previous):
        if current is None:
            return
        self._current_id = current.data(Qt.UserRole)["id"]
        self._refresh_entries()

    def _refresh_entries(self):
        self.tree.clear()
        if self._current_id is None:
            return
        try:
            tl.reconcile_timeline_sessions(self._current_id)
            data = tl.get_timeline_entries(self._current_id)
        except Exception as e:
            self.detail.setText(f"读取失败：{e}")
            return
        for interval in data["intervals"]:
            self._add_interval_item(interval, None)
        for marker in data["markers"]:
            self._add_marker_item(marker, None)
        active = tl.active_interval()
        self.btn_end_interval.setEnabled(
            bool(active and active["timeline_id"] == self._current_id))
        self.tree.expandAll()

    def _add_interval_item(self, interval, parent_item):
        end = interval["end_at"]
        duration = (end - interval["start_at"]).total_seconds() if end else (
            datetime.datetime.now() - interval["start_at"]).total_seconds()
        label = "区间" if end else "区间·进行中"
        item = QTreeWidgetItem([
            _fmt_time(interval["start_at"]),
            label,
            _entry_title(interval),
            _fmt_duration(duration),
        ])
        item.setData(0, Qt.UserRole, ("interval", interval))
        if parent_item is None:
            self.tree.addTopLevelItem(item)
        else:
            parent_item.addChild(item)
        for child in interval["children"]:
            self._add_interval_item(child, item)
        for marker in interval["markers"]:
            self._add_marker_item(marker, item)
        return item

    def _add_marker_item(self, marker, parent_item):
        item = QTreeWidgetItem([
            _fmt_time(marker["occurred_at"]),
            "节点",
            _entry_title(marker),
            "点",
        ])
        item.setData(0, Qt.UserRole, ("marker", marker))
        if parent_item is None:
            self.tree.addTopLevelItem(item)
        else:
            parent_item.addChild(item)
        return item

    def _selected_entry(self):
        item = self.tree.currentItem()
        if item is None:
            return None, None
        kind, data = item.data(0, Qt.UserRole)
        return kind, data

    def _on_tree_selection(self, current, _previous):
        if current is None:
            self.detail.setText("选择一个节点或区间查看详情。")
            return
        kind, data = current.data(0, Qt.UserRole)
        lines = [
            f"{'区间' if kind == 'interval' else '节点'}：{_entry_title(data)}",
        ]
        if kind == "interval":
            end = data["end_at"] or datetime.datetime.now()
            lines.append(f"时间：{_fmt_time(data['start_at'])} → "
                         f"{_fmt_time(data['end_at']) if data['end_at'] else '进行中'}")
            try:
                focus = tl.focus_for_range(data["start_at"], end)
                lines.append(
                    f"墙钟 {_fmt_duration(focus['wall_seconds'])} · "
                    f"专注 {_fmt_duration(focus['focus_seconds'])} · "
                    f"间断 {_fmt_duration(focus['gap_seconds'])}")
                if focus["by_app"]:
                    parts = [f"{a['app_name']} {_fmt_duration(a['seconds'])}"
                             for a in focus["by_app"][:4]]
                    lines.append("应用：" + "，".join(parts))
            except Exception:
                pass
        else:
            lines.append(f"时间：{_fmt_time(data['occurred_at'])}")
            try:
                focus = tl.focus_for_point(data["occurred_at"])
                if focus:
                    lines.append(
                        f"当时专注：{focus['app_name']} · "
                        f"{_fmt_duration(focus['seconds'])}")
                else:
                    lines.append("当时专注：无匹配记录")
            except Exception:
                pass
        if data.get("content") or data.get("description"):
            lines.append(data.get("content") or data.get("description"))
        if data.get("mood_type"):
            score = data.get("mood_score")
            mood_text = mood_label(data["mood_type"])
            if score is not None:
                mood_text += f" {float(score):.1f}/10"
            lines.append(f"心情：{mood_text}")
        if data.get("session_id"):
            lines.append(f"关联会话：#{data['session_id']}")
        elif data.get("source_session_uid"):
            lines.append("关联会话：等待该会话保存后回填")
        self.detail.setText("\n".join(lines))

    def _new_timeline(self):
        title, ok = QInputDialog.getText(self, "新建时间线", "名称：")
        if not ok:
            return
        row = tl.create_timeline(title)
        self.reload(row["id"])

    def _delete_timeline(self):
        if self._current_id is None:
            return
        reply = QMessageBox.question(
            self, "删除时间线", "将删除该时间线及其节点/区间，是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        tl.delete_timeline(self._current_id)
        self._current_id = None
        self.reload()

    def _add_marker(self):
        if self._current_id is None:
            return
        if MarkerDialog(self, self._current_id).exec() == QDialog.Accepted:
            self._refresh_entries()

    def _start_interval(self):
        if self._current_id is None:
            return
        if IntervalDialog(self, self._current_id).exec() == QDialog.Accepted:
            self._refresh_entries()

    def _end_interval(self):
        active = tl.active_interval()
        if not active or active["timeline_id"] != self._current_id:
            return
        try:
            tl.end_interval(active["id"])
            self._refresh_entries()
        except tl.TimelineError as e:
            QMessageBox.warning(self, "无法结束", str(e))

    def _edit_selected(self):
        kind, data = self._selected_entry()
        if kind is None:
            return
        if kind == "marker":
            if MarkerDialog(self, data["timeline_id"], data).exec() == QDialog.Accepted:
                self._refresh_entries()
        else:
            if IntervalDialog(self, data["timeline_id"], data).exec() == QDialog.Accepted:
                self._refresh_entries()

    def _delete_selected(self):
        kind, data = self._selected_entry()
        if kind is None:
            return
        reply = QMessageBox.question(
            self, "删除", "确定删除所选记录？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        try:
            if kind == "marker":
                tl.delete_marker(data["id"])
            else:
                tl.delete_interval(data["id"])
            self._refresh_entries()
        except tl.TimelineError as e:
            QMessageBox.warning(self, "无法删除", str(e))

    def _link_recent_session(self):
        if self._current_id is None:
            return
        session_id = tl.latest_session_id()
        if session_id is None:
            QMessageBox.information(self, "提示", "最近没有已保存的会话。")
            return
        tl.link_session(self._current_id, session_id)
        self.detail.setText(f"已关联会话 #{session_id}。")


class TimelineDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("时间线")
        self.resize(980, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TimelinePage(self))
