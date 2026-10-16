"""AI 评价对话框：读取本地使用统计，调用常见 LLM 接口生成评价。

交互：顶部选择时间范围 → 「生成评价」→ 后台线程请求 → 在文本框内展示
Markdown 结果。右上角「设置」展开接口配置（格式 / 地址 / Key / 模型）。
配置持久化在 settings.json（见 core.ai_review）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QThread, QObject, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel,
    QTextEdit, QLineEdit, QComboBox, QFrame, QButtonGroup, QDialogButtonBox,
)

from core import analysis as an
from core import ai_review as ar

_PLACEHOLDER = (
    "点击「生成评价」，AI 会结合你的使用记录，点评作息习惯与常用软件。\n"
    "首次使用请先点右上角「设置」填写 API Key（支持 OpenAI 兼容 / Anthropic）。"
)


class _ReviewWorker(QObject):
    finished = Signal(bool, str)

    def __init__(self, scope: str, cfg: ar.AiConfig):
        super().__init__()
        self._scope = scope
        self._cfg = cfg

    @Slot()
    def run(self):
        try:
            ok, res = ar.run_review(self._scope, self._cfg)
        except Exception as e:  # noqa: BLE001
            ok, res = False, str(e)
        self.finished.emit(bool(ok), str(res))


class AiReviewDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI 评价")
        self.resize(820, 640)
        self._scope = an.SCOPE_WEEK
        self._thread = None
        self._worker = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ---- 顶部：时间范围 + 设置开关 ----
        bar = QHBoxLayout()
        bar.addWidget(QLabel("范围:"))
        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        self._scope_btns = {}
        for scope in (an.SCOPE_TODAY, an.SCOPE_WEEK, an.SCOPE_30D, an.SCOPE_ALL):
            b = QPushButton(an.SCOPE_LABELS[scope])
            b.setCheckable(True)
            b.setProperty("stat_mode", True)
            b.setFixedHeight(32)
            b.setFixedWidth(84)
            b.clicked.connect(lambda _c=False, s=scope: self._set_scope(s))
            bar.addWidget(b)
            self.scope_group.addButton(b)
            self._scope_btns[scope] = b
        self._scope_btns[an.SCOPE_WEEK].setChecked(True)
        bar.addStretch()
        self.btn_config = QPushButton("设置")
        self.btn_config.setCheckable(True)
        self.btn_config.setFixedHeight(32)
        self.btn_config.toggled.connect(self._toggle_config)
        bar.addWidget(self.btn_config)
        root.addLayout(bar)

        # ---- 接口配置面板 ----
        self.config_panel = self._build_config_panel()
        root.addWidget(self.config_panel)

        # ---- 生成按钮 + 状态 ----
        row = QHBoxLayout()
        self.btn_generate = QPushButton("生成评价")
        self.btn_generate.setFixedHeight(36)
        self.btn_generate.clicked.connect(self._generate)
        row.addWidget(self.btn_generate)
        self.status = QLabel("")
        self.status.setProperty("role", "muted")
        row.addWidget(self.status, 1)
        root.addLayout(row)

        # ---- 输出 ----
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText(_PLACEHOLDER)
        root.addWidget(self.output, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._load_config_to_ui()

    # ---------------- 配置面板 ----------------

    def _build_config_panel(self) -> QFrame:
        panel = QFrame()
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 4, 0, 4)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        grid.addWidget(QLabel("接口格式"), 0, 0)
        self.combo_provider = QComboBox()
        for key, preset in ar.PROVIDER_PRESETS.items():
            self.combo_provider.addItem(preset["label"], key)
        grid.addWidget(self.combo_provider, 0, 1, 1, 3)

        grid.addWidget(QLabel("接口地址"), 1, 0)
        self.edit_base = QLineEdit()
        self.edit_base.setPlaceholderText("https://api.openai.com/v1")
        grid.addWidget(self.edit_base, 1, 1, 1, 3)

        grid.addWidget(QLabel("API Key"), 2, 0)
        self.edit_key = QLineEdit()
        self.edit_key.setEchoMode(QLineEdit.Password)
        self.edit_key.setPlaceholderText("sk-...")
        grid.addWidget(self.edit_key, 2, 1, 1, 3)

        grid.addWidget(QLabel("模型"), 3, 0)
        self.edit_model = QLineEdit()
        self.edit_model.setPlaceholderText("gpt-4o-mini")
        grid.addWidget(self.edit_model, 3, 1)
        self.btn_save = QPushButton("保存配置")
        self.btn_save.setFixedHeight(30)
        self.btn_save.clicked.connect(self._save_config)
        grid.addWidget(self.btn_save, 3, 2)
        grid.setColumnStretch(3, 1)

        self.combo_provider.currentIndexChanged.connect(self._on_provider_changed)
        return panel

    def _load_config_to_ui(self):
        cfg = ar.load_config()
        idx = self.combo_provider.findData(cfg.provider)
        if idx >= 0:
            self.combo_provider.blockSignals(True)
            self.combo_provider.setCurrentIndex(idx)
            self.combo_provider.blockSignals(False)
        self.edit_base.setText(cfg.base_url)
        self.edit_key.setText(cfg.api_key)
        self.edit_model.setText(cfg.model)

        # 未配置 Key 时默认展开配置面板
        show = not cfg.api_key
        self.btn_config.setChecked(show)
        self.config_panel.setVisible(show)

    def _toggle_config(self, checked: bool):
        self.config_panel.setVisible(checked)

    def _on_provider_changed(self, _idx: int):
        provider = self.combo_provider.currentData()
        preset = ar.PROVIDER_PRESETS.get(provider)
        if not preset:
            return
        # 字段为空或仍是某个预设的默认值时，回填新预设的默认值
        known_bases = {p["base_url"] for p in ar.PROVIDER_PRESETS.values()}
        known_models = {p["model"] for p in ar.PROVIDER_PRESETS.values()}
        if not self.edit_base.text().strip() or self.edit_base.text().strip() in known_bases:
            self.edit_base.setText(preset["base_url"])
        if not self.edit_model.text().strip() or self.edit_model.text().strip() in known_models:
            self.edit_model.setText(preset["model"])

    def _current_config(self) -> ar.AiConfig:
        return ar.AiConfig(
            provider=self.combo_provider.currentData() or ar.PROVIDER_OPENAI,
            base_url=self.edit_base.text().strip(),
            api_key=self.edit_key.text().strip(),
            model=self.edit_model.text().strip(),
            timeout=ar.DEFAULT_TIMEOUT,
        )

    def _save_config(self):
        ar.save_config(self._current_config())
        self.status.setText("配置已保存")
        self.status.setStyleSheet("color: #16a34a;")

    # ---------------- 生成 ----------------

    def _set_scope(self, scope: str):
        self._scope = scope

    def _generate(self):
        if self._thread is not None:
            return
        cfg = self._current_config()
        ar.save_config(cfg)  # 顺手保存，避免用户忘记
        if not cfg.api_key:
            self.status.setText("请先在「设置」中填写 API Key")
            self.status.setStyleSheet("color: #dc2626;")
            self.btn_config.setChecked(True)
            return

        self.btn_generate.setEnabled(False)
        self.status.setStyleSheet("")
        self.status.setText("生成中…")
        self.output.setPlainText("正在请求 AI，请稍候…")

        self._thread = QThread(self)
        self._worker = _ReviewWorker(self._scope, cfg)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_finished)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()

    @Slot(bool, str)
    def _on_finished(self, ok: bool, text: str):
        self.btn_generate.setEnabled(True)
        if ok:
            self.status.setText("生成完成")
            self.status.setStyleSheet("color: #16a34a;")
            try:
                self.output.setMarkdown(text)
            except Exception:
                self.output.setPlainText(text)
        else:
            self.status.setText("生成失败")
            self.status.setStyleSheet("color: #dc2626;")
            self.output.setPlainText(text)

    def _cleanup_thread(self):
        if self._worker is not None:
            self._worker.deleteLater()
        if self._thread is not None:
            self._thread.deleteLater()
        self._worker = None
        self._thread = None

    def closeEvent(self, event):
        # 若仍在请求，等待线程收尾（不强制中断网络请求）
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(2000)
        super().closeEvent(event)
