# -*- coding: utf-8 -*-
"""
《白銀之城》厄什栗（Ashley）桌面小寵物
功能：
1. 永遠保持在桌面最上層（無邊框透明視窗、可自由拖曳、系統匣圖示、右鍵選單）
2. 定時 30 分鐘提醒喝水（厄什栗風格語音氣泡 + 可選提示音 + 一鍵測試/重置）
3. 偵測遊玩同一個遊戲過久（預設 60 分鐘）並提醒休息（Windows 前景視窗精準偵測 + 可跨平台退回行程偵測）

安裝需求：
    pip install PyQt6 psutil

執行方式：
    python ashley_pet.py

自訂立繪（選用）：
    在同目錄建立 sprites/ 資料夾並放入透明背景 PNG 或 GIF：
    - sprites/idle.png 或 sprites/idle.gif      （待機動作）
    - sprites/remind.png 或 sprites/remind.gif  （提醒喝水/休息時的表情）
    若未放入圖片，會自動使用內建的 Q 版向量繪製形象，開箱即用。
"""

import ctypes
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    import psutil
except ImportError:
    psutil = None

from PyQt6.QtCore import (
    QPoint,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QMovie,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSpinBox,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "ashley_config.json"
SPRITES_DIR = APP_DIR / "sprites"

DEFAULT_CONFIG = {
    "water_interval_minutes": 30,
    "game_limit_minutes": 60,
    "game_grace_minutes": 5,
    "check_interval_seconds": 20,
    "always_on_top": True,
    "play_sound": True,
    "pet_size": 170,
    "pos_x": None,
    "pos_y": None,
    "show_status_badge": True,
    # 內建常見遊戲執行檔名稱（小寫比對，支援關鍵字部分符合）
    # 你也可以透過右鍵選單「管理遊戲監測清單」隨時新增或修改
    "game_keywords": [
        "silverpalace",
        "silver_palace",
        "genshinimpact",
        "yuanshen",
        "starrail",
        "honkai",
        "zenlesszonezero",
        "wuthering",
        "client-win64-shipping",
        "valorant",
        "league of legends",
        "cs2",
        "dota2",
        "eldenring",
        "cyberpunk2077",
        "minecraft",
        "javaw",
        "apex",
        "r5apex",
        "overwatch",
        "helldivers2",
        "palworld",
        "terraria",
        "stardew valley",
    ],
    # 自訂排除清單（避免把瀏覽器、啟動器誤判為遊戲）
    "ignore_keywords": [
        "chrome",
        "msedge",
        "firefox",
        "discord",
        "steamwebhelper",
        "explorer",
        "code",
        "pycharm",
        "notepad",
    ],
}

WATER_MESSAGES = [
    "已經過了 30 分鐘了。\n在火勢失控前，先喝口水降溫吧。",
    "文書助手的提醒：\n補充水分能讓思考更縝密喔。",
    "別只顧著盯螢幕……\n喝口水，順便讓眼睛歇一會兒。",
    "今夜的魔法還沒結束，\n先喝杯水再繼續吧。",
]

GAME_MESSAGES = [
    "你已經持續玩「{game}」{mins} 分鐘了。\n就算是淬火狀態也需要冷卻，起來休息一下吧。",
    "連續遊玩「{game}」超過 {mins} 分鐘了……\n放下操作，活動一下肩膀和眼睛。",
    "「{game}」的熱度太高了（{mins} 分鐘）。\n先暫停一會兒，別讓自己過熱了。",
]

IDLE_GREETINGS = [
    "有什麼需要幫忙記錄的嗎？",
    "我會安靜待在角落陪你的。",
    "記得適時補水，別讓自己過熱。",
    "灰燼之後總會迎來新的光芒。",
]


def load_config() -> dict:
    config = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                config.update(loaded)
        except Exception:
            pass
    else:
        save_config(config)
    return config


def save_config(config: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_foreground_process_name_windows() -> Optional[str]:
    """在 Windows 上取得目前作用中（前景）視窗的執行檔名稱。"""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or psutil is None:
            return None
        proc = psutil.Process(pid.value)
        return proc.name()
    except Exception:
        return None


def detect_active_game(config: dict) -> Optional[str]:
    """
    偵測目前是否正在遊玩遊戲。
    Windows 優先檢查前景視窗，確保只有在真正遊玩（而非掛在背景）時才計時；
    若為其他平台或前景偵測無結果，則檢查執行中行程。
    """
    if psutil is None:
        return None

    keywords = [k.strip().lower() for k in config.get("game_keywords", []) if k.strip()]
    ignores = [k.strip().lower() for k in config.get("ignore_keywords", []) if k.strip()]
    if not keywords:
        return None

    def match_name(name: str) -> Optional[str]:
        low = name.lower()
        if any(ig in low for ig in ignores):
            return None
        for kw in keywords:
            if kw in low:
                # 去掉 .exe 讓顯示更清爽
                return name[:-4] if low.endswith(".exe") else name
        return None

    # 1) Windows 優先：檢查前景視窗
    fg = get_foreground_process_name_windows()
    if fg:
        hit = match_name(fg)
        if hit:
            return hit
        # 若使用者正在看其他視窗，仍檢查遊戲是否在背景開著（可選寬容判斷）
        return None

    # 2) 其他平台退回：掃描行程列表
    try:
        for proc in psutil.process_iter(["name"]):
            pname = proc.info.get("name") or ""
            hit = match_name(pname)
            if hit:
                return hit
    except Exception:
        pass

    return None


class SpeechBubble(QWidget):
    """厄什栗頭上的提醒對話氣泡（點擊即可關閉）。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._text = ""
        self._accent = QColor("#E87A3E")  # 燃燒橙焰色

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 20)

        self.title_label = QLabel("厄什栗")
        self.title_label.setFont(QFont("Microsoft JhengHei", 9, QFont.Weight.Bold))
        self.title_label.setStyleSheet("color: #F6C28B; background: transparent;")

        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(230)
        self.label.setFont(QFont("Microsoft JhengHei", 10))
        self.label.setStyleSheet("color: #F5F2EE; background: transparent;")

        self.hint_label = QLabel("點擊關閉")
        self.hint_label.setFont(QFont("Microsoft JhengHei", 8))
        self.hint_label.setStyleSheet("color: #A6A09A; background: transparent;")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignRight)

        layout.addWidget(self.title_label)
        layout.addWidget(self.label)
        layout.addWidget(self.hint_label)

        self.auto_hide_timer = QTimer(self)
        self.auto_hide_timer.setSingleShot(True)
        self.auto_hide_timer.timeout.connect(self.hide)

    def show_message(
        self,
        text: str,
        anchor_rect_center_x: int,
        anchor_top_y: int,
        accent_hex: str = "#E87A3E",
        auto_hide_ms: int = 15000,
    ) -> None:
        self._text = text
        self._accent = QColor(accent_hex)
        self.label.setText(text)
        self.adjustSize()

        x = anchor_rect_center_x - self.width() // 2
        y = anchor_top_y - self.height() + 4

        # 避免超出螢幕邊界
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            x = max(geo.left() + 8, min(x, geo.right() - self.width() - 8))
            if y < geo.top() + 8:
                y = anchor_top_y + 185

        self.move(x, y)
        self.show()
        self.raise_()

        if auto_hide_ms > 0:
            self.auto_hide_timer.start(auto_hide_ms)
        else:
            self.auto_hide_timer.stop()

    def mousePressEvent(self, event):
        self.auto_hide_timer.stop()
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(2, 2, self.width() - 4, self.height() - 14)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)

        # 氣泡尾巴
        tail_x = self.width() / 2
        path.moveTo(tail_x - 8, rect.bottom())
        path.lineTo(tail_x, rect.bottom() + 9)
        path.lineTo(tail_x + 8, rect.bottom())

        # 深銀炭半透明背景（貼合白銀之城與餘燼氛圍）
        painter.setBrush(QColor(28, 30, 38, 238))
        pen = QPen(self._accent, 1.8)
        painter.setPen(pen)
        painter.drawPath(path)


class SettingsDialog(QDialog):
    """設定視窗：調整喝水間隔、遊戲提醒時間與遊戲清單。"""

    def __init__(self, config: dict, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("厄什栗桌寵設定")
        self.setMinimumWidth(380)
        self.config = dict(config)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.water_spin = QSpinBox()
        self.water_spin.setRange(1, 240)
        self.water_spin.setValue(int(config.get("water_interval_minutes", 30)))
        self.water_spin.setSuffix(" 分鐘")
        form.addRow("喝水提醒間隔：", self.water_spin)

        self.game_spin = QSpinBox()
        self.game_spin.setRange(1, 480)
        self.game_spin.setValue(int(config.get("game_limit_minutes", 60)))
        self.game_spin.setSuffix(" 分鐘")
        form.addRow("同一遊戲連續遊玩上限：", self.game_spin)

        self.grace_spin = QSpinBox()
        self.grace_spin.setRange(1, 60)
        self.grace_spin.setValue(int(config.get("game_grace_minutes", 5)))
        self.grace_spin.setSuffix(" 分鐘")
        form.addRow("切換/關閉遊戲寬限時間：", self.grace_spin)

        self.size_spin = QSpinBox()
        self.size_spin.setRange(100, 360)
        self.size_spin.setValue(int(config.get("pet_size", 170)))
        self.size_spin.setSuffix(" px")
        form.addRow("桌寵大小：", self.size_spin)

        self.keywords_edit = QTextEdit()
        self.keywords_edit.setPlainText("\n".join(config.get("game_keywords", [])))
        self.keywords_edit.setMaximumHeight(140)
        form.addRow("監測遊戲關鍵字\n（每行一個）：", self.keywords_edit)

        layout.addLayout(form)

        tip = QLabel("提示：執行檔名稱小寫部分符合即可，例如 silverpalace、genshinimpact、valorant。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #666; font-size: 11px;")
        layout.addWidget(tip)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_updated_config(self) -> dict:
        kws = [
            line.strip().lower()
            for line in self.keywords_edit.toPlainText().splitlines()
            if line.strip()
        ]
        self.config["water_interval_minutes"] = self.water_spin.value()
        self.config["game_limit_minutes"] = self.game_spin.value()
        self.config["game_grace_minutes"] = self.grace_spin.value()
        self.config["pet_size"] = self.size_spin.value()
        self.config["game_keywords"] = kws
        return self.config


class AshleyDesktopPet(QWidget):
    """厄什栗桌面小寵物主視窗。"""

    def __init__(self):
        super().__init__()
        self.config = load_config()

        # 狀態變數
        self._drag_pos: Optional[QPoint] = None
        self._drag_moved = False
        self._anim_phase = 0.0
        self._bounce_t = 0.0
        self._mood = "idle"  # idle | remind | water | game
        self._water_msg_idx = 0
        self._game_msg_idx = 0
        self._greeting_idx = 0

        # 遊戲遊玩計時狀態
        self._current_game: Optional[str] = None
        self._game_start_ts: Optional[float] = None
        self._last_seen_game_ts: Optional[float] = None
        self._last_game_alert_ts: Optional[float] = None

        # 喝水倒數狀態（記錄下次提醒時間）
        self._water_elapsed_seconds = 0

        # 自訂立繪快取
        self._idle_movie: Optional[QMovie] = None
        self._remind_movie: Optional[QMovie] = None
        self._idle_pixmap: Optional[QPixmap] = None
        self._remind_pixmap: Optional[QPixmap] = None
        self._load_custom_sprites()

        # 建立對話氣泡
        self.bubble = SpeechBubble()

        # 初始化視窗屬性（無邊框、透明背景、置頂）
        self._apply_window_flags()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        size = int(self.config.get("pet_size", 170))
        self.resize(size, size + (32 if self.config.get("show_status_badge", True) else 0))

        # 恢復上次位置或置於螢幕右下角
        self._restore_position()

        # 建立系統匣圖示
        self._init_tray_icon()

        # 1) 呼吸 / 漂浮微動畫計時器 (30 FPS)
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._tick_animation)
        self.anim_timer.start(33)

        # 2) 每秒更新喝水倒數
        self.water_timer = QTimer(self)
        self.water_timer.timeout.connect(self._tick_water)
        self.water_timer.start(1000)

        # 3) 定時檢查前景遊戲
        self.game_timer = QTimer(self)
        self.game_timer.timeout.connect(self._check_game)
        check_ms = max(5, int(self.config.get("check_interval_seconds", 20))) * 1000
        self.game_timer.start(check_ms)

        # 啟動問候
        QTimer.singleShot(800, lambda: self._say("已就位。我會每 30 分鐘提醒你喝水，也會盯著你的遊戲時間。".replace("30", str(self.config.get("water_interval_minutes", 30)))))

    def _apply_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self.config.get("always_on_top", True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def _restore_position(self) -> None:
        px = self.config.get("pos_x")
        py = self.config.get("pos_y")
        if isinstance(px, int) and isinstance(py, int):
            self.move(px, py)
            return
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.right() - self.width() - 40, geo.bottom() - self.height() - 30)

    def _load_custom_sprites(self) -> None:
        """若 sprites/ 資料夾中有圖片或 GIF，優先載入。"""
        if not SPRITES_DIR.exists():
            return
        for base, movie_attr, pix_attr in (
            ("idle", "_idle_movie", "_idle_pixmap"),
            ("remind", "_remind_movie", "_remind_pixmap"),
        ):
            gif_path = SPRITES_DIR / f"{base}.gif"
            png_path = SPRITES_DIR / f"{base}.png"
            if gif_path.exists():
                movie = QMovie(str(gif_path))
                movie.start()
                setattr(self, movie_attr, movie)
            elif png_path.exists():
                pix = QPixmap(str(png_path))
                if not pix.isNull():
                    setattr(self, pix_attr, pix)

    def _init_tray_icon(self) -> None:
        self.tray = QSystemTrayIcon(self)
        icon_pix = QPixmap(64, 64)
        icon_pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(icon_pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._draw_ashley_chibi(p, 32, 34, 0.55, 0.0, False)
        p.end()
        self.tray.setIcon(QIcon(icon_pix))
        self.tray.setToolTip("厄什栗桌面小寵物")
        self.tray.setContextMenu(self._build_context_menu())
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show()
            self.raise_()

    def _build_context_menu(self) -> QMenu:
        menu = QMenu()

        # 狀態列（唯讀資訊）
        water_left_min = max(
            0,
            int(self.config.get("water_interval_minutes", 30))
            - self._water_elapsed_seconds // 60,
        )
        info_water = QAction(f"距下次喝水：約 {water_left_min} 分鐘", menu)
        info_water.setEnabled(False)
        menu.addAction(info_water)

        if self._current_game and self._game_start_ts:
            played_min = int((time.time() - self._game_start_ts) // 60)
            info_game = QAction(f"遊玩中：{self._current_game}（{played_min} 分鐘）", menu)
        else:
            info_game = QAction("遊玩中：未偵測到遊戲", menu)
        info_game.setEnabled(False)
        menu.addAction(info_game)

        menu.addSeparator()

        act_reset_water = QAction("我喝過水了（重置 30 分鐘）", menu)
        act_reset_water.triggered.connect(self._reset_water_timer)
        menu.addAction(act_reset_water)

        act_test_water = QAction("測試喝水提醒", menu)
        act_test_water.triggered.connect(self._trigger_water_reminder)
        menu.addAction(act_test_water)

        act_test_game = QAction("測試遊戲休息提醒", menu)
        act_test_game.triggered.connect(
            lambda: self._trigger_game_reminder("白銀之城", int(self.config.get("game_limit_minutes", 60)))
        )
        menu.addAction(act_test_game)

        menu.addSeparator()

        act_top = QAction("永遠保持在最上層", menu)
        act_top.setCheckable(True)
        act_top.setChecked(bool(self.config.get("always_on_top", True)))
        act_top.triggered.connect(self._toggle_always_on_top)
        menu.addAction(act_top)

        act_sound = QAction("提醒時播放提示音", menu)
        act_sound.setCheckable(True)
        act_sound.setChecked(bool(self.config.get("play_sound", True)))
        act_sound.triggered.connect(self._toggle_sound)
        menu.addAction(act_sound)

        act_badge = QAction("顯示迷你倒數標示", menu)
        act_badge.setCheckable(True)
        act_badge.setChecked(bool(self.config.get("show_status_badge", True)))
        act_badge.triggered.connect(self._toggle_status_badge)
        menu.addAction(act_badge)

        act_add_game = QAction("新增目前前景程式到遊戲清單…", menu)
        act_add_game.triggered.connect(self._quick_add_game)
        menu.addAction(act_add_game)

        act_settings = QAction("設定時間與遊戲清單…", menu)
        act_settings.triggered.connect(self._open_settings)
        menu.addAction(act_settings)

        menu.addSeparator()

        act_quit = QAction("退出厄什栗", menu)
        act_quit.triggered.connect(self._quit_app)
        menu.addAction(act_quit)

        return menu

    def _toggle_always_on_top(self, checked: bool) -> None:
        self.config["always_on_top"] = checked
        save_config(self.config)
        self._apply_window_flags()
        self.show()
        self.raise_()

    def _toggle_sound(self, checked: bool) -> None:
        self.config["play_sound"] = checked
        save_config(self.config)

    def _toggle_status_badge(self, checked: bool) -> None:
        self.config["show_status_badge"] = checked
        save_config(self.config)
        size = int(self.config.get("pet_size", 170))
        self.resize(size, size + (32 if checked else 0))
        self.update()

    def _reset_water_timer(self) -> None:
        self._water_elapsed_seconds = 0
        self._mood = "idle"
        self._say("做得很好，計時器已為你重新開始。", "#6EB5E5", 5000)

    def _quick_add_game(self) -> None:
        suggested = get_foreground_process_name_windows() or ""
        if suggested.lower().endswith(".exe"):
            suggested = suggested[:-4]
        text, ok = QInputDialog.getText(
            self,
            "新增監測遊戲",
            "輸入遊戲執行檔名稱（小寫部分符合即可）：",
            QLineEdit.EchoMode.Normal,
            suggested.lower(),
        )
        if ok and text.strip():
            kw = text.strip().lower()
            kws: List[str] = self.config.get("game_keywords", [])
            if kw not in kws:
                kws.append(kw)
                self.config["game_keywords"] = kws
                save_config(self.config)
            self._say(f"已將「{kw}」加入遊戲監測清單。", "#F6C28B", 6000)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.config = dlg.get_updated_config()
            save_config(self.config)
            new_size = int(self.config.get("pet_size", 170))
            self.resize(new_size, new_size + (32 if self.config.get("show_status_badge", True) else 0))
            self._say("設定已更新。", "#F6C28B", 4000)

    def _quit_app(self) -> None:
        self.config["pos_x"] = self.x()
        self.config["pos_y"] = self.y()
        save_config(self.config)
        self.bubble.hide()
        self.tray.hide()
        QApplication.quit()

    def _say(self, text: str, accent_hex: str = "#E87A3E", auto_hide_ms: int = 12000) -> None:
        center_x = self.x() + self.width() // 2
        top_y = self.y()
        self.bubble.show_message(text, center_x, top_y, accent_hex, auto_hide_ms)

    def _play_beep(self) -> None:
        if self.config.get("play_sound", True):
            QApplication.beep()

    def _tick_animation(self) -> None:
        self._anim_phase += 0.08
        if self._bounce_t > 0.0:
            self._bounce_t = max(0.0, self._bounce_t - 0.055)
        self.update()

    def _tick_water(self) -> None:
        self._water_elapsed_seconds += 1
        interval_sec = max(1, int(self.config.get("water_interval_minutes", 30))) * 60
        if self._water_elapsed_seconds >= interval_sec:
            self._water_elapsed_seconds = 0
            self._trigger_water_reminder()

    def _trigger_water_reminder(self) -> None:
        msg = WATER_MESSAGES[self._water_msg_idx % len(WATER_MESSAGES)]
        self._water_msg_idx += 1
        self._mood = "water"
        self._bounce_t = 1.0
        self._play_beep()
        self._say(msg, "#5FB7E5", 20000)
        if self.tray.isVisible():
            self.tray.showMessage("厄什栗提醒你喝水", msg.replace("\n", " "), QSystemTrayIcon.MessageIcon.Information, 5000)
        QTimer.singleShot(12000, self._reset_mood)

    def _check_game(self) -> None:
        now = time.time()
        detected = detect_active_game(self.config)
        grace_sec = max(1, int(self.config.get("game_grace_minutes", 5))) * 60
        limit_sec = max(1, int(self.config.get("game_limit_minutes", 60))) * 60

        if detected:
            self._last_seen_game_ts = now
            if self._current_game != detected:
                self._current_game = detected
                self._game_start_ts = now
                self._last_game_alert_ts = None
            else:
                elapsed = now - (self._game_start_ts or now)
                # 達到上限且距離上次提醒至少 15 分鐘（避免狂洗）
                if elapsed >= limit_sec:
                    if self._last_game_alert_ts is None or (now - self._last_game_alert_ts) >= 900:
                        self._last_game_alert_ts = now
                        self._trigger_game_reminder(detected, int(elapsed // 60))
        else:
            # 超過寬限時間才重置遊戲計時，避免切視窗回訊息就被歸零
            if self._current_game and self._last_seen_game_ts:
                if (now - self._last_seen_game_ts) >= grace_sec:
                    self._current_game = None
                    self._game_start_ts = None
                    self._last_seen_game_ts = None
                    self._last_game_alert_ts = None

    def _trigger_game_reminder(self, game_name: str, mins: int) -> None:
        template = GAME_MESSAGES[self._game_msg_idx % len(GAME_MESSAGES)]
        self._game_msg_idx += 1
        msg = template.format(game=game_name, mins=mins)
        self._mood = "game"
        self._bounce_t = 1.0
        self._play_beep()
        self._say(msg, "#F06A3E", 25000)
        if self.tray.isVisible():
            self.tray.showMessage("厄什栗提醒你休息", msg.replace("\n", " "), QSystemTrayIcon.MessageIcon.Warning, 6000)
        QTimer.singleShot(12000, self._reset_mood)

    def _reset_mood(self) -> None:
        self._mood = "idle"

    # ── 滑鼠拖曳與右鍵選單 ──────────────────────────────────────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_moved = False
        elif event.button() == Qt.MouseButton.RightButton:
            menu = self._build_context_menu()
            menu.exec(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and self._drag_pos is not None:
            new_pos = event.globalPosition().toPoint() - self._drag_pos
            if (new_pos - self.pos()).manhattanLength() > 3:
                self._drag_moved = True
            self.move(new_pos)
            # 若對話氣泡開著，跟著移動
            if self.bubble.isVisible():
                self.bubble.move(
                    self.x() + self.width() // 2 - self.bubble.width() // 2,
                    self.y() - self.bubble.height() + 4,
                )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._drag_moved:
                # 輕點一下厄什栗會開心彈跳並打招呼
                self._bounce_t = 1.0
                msg = IDLE_GREETINGS[self._greeting_idx % len(IDLE_GREETINGS)]
                self._greeting_idx += 1
                self._say(msg, "#E87A3E", 6000)
            else:
                self.config["pos_x"] = self.x()
                self.config["pos_y"] = self.y()
                save_config(self.config)
            self._drag_pos = None

    # ── 繪製桌寵（優先自訂圖片，否則使用內建 Q 版厄什栗向量形象） ──────
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        show_badge = bool(self.config.get("show_status_badge", True))
        badge_space = 32 if show_badge else 0
        body_h = max(100, self.height() - badge_space)

        is_remind = self._mood in ("water", "game")
        is_water = self._mood == "water"
        is_game = self._mood == "game"

        # 呼吸浮動 + 點擊彈跳 + 提醒輕搖
        bob = math.sin(self._anim_phase * 0.9) * 3.2
        if self._bounce_t > 0.0:
            bob -= math.sin(self._bounce_t * math.pi) * 14.0
        if is_remind:
            bob -= abs(math.sin(self._anim_phase * 2.1)) * 5.0

        # 1) 嘗試繪製使用者自訂圖片/GIF
        movie = self._remind_movie if (is_remind and self._remind_movie) else self._idle_movie
        pix = self._remind_pixmap if (is_remind and self._remind_pixmap) else self._idle_pixmap

        drew_custom = False
        if movie and movie.isValid():
            frame = movie.currentPixmap()
            if not frame.isNull():
                scaled = frame.scaled(
                    self.width() - 10,
                    body_h - 14,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = (self.width() - scaled.width()) // 2
                y = int((body_h - scaled.height()) // 2 + bob)
                painter.drawPixmap(x, y, scaled)
                drew_custom = True

        if not drew_custom and pix and not pix.isNull():
            scaled = pix.scaled(
                self.width() - 10,
                body_h - 14,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - scaled.width()) // 2
            y = int((body_h - scaled.height()) // 2 + bob)
            painter.drawPixmap(x, y, scaled)
            drew_custom = True

        # 2) 內建精緻 Q 版厄什栗（白銀之城 × 餘燼 × 灰姑娘維多利亞風）
        if not drew_custom:
            scale = min(self.width(), body_h) / 172.0
            self._draw_ashley_chibi(
                painter,
                self.width() / 2.0,
                body_h / 2.0 + 4 * scale + bob,
                scale,
                self._anim_phase,
                is_remind,
                is_water=is_water,
                is_game=is_game,
                bounce_t=self._bounce_t,
            )

        # 3) 迷你狀態標示（喝水倒數 / 遊戲連續時間）
        if show_badge:
            self._draw_status_badge(painter, body_h)

    def _draw_status_badge(self, p: QPainter, top_y: int) -> None:
        interval_sec = max(1, int(self.config.get("water_interval_minutes", 30))) * 60
        rem_sec = max(0, interval_sec - self._water_elapsed_seconds)
        rem_min = rem_sec // 60
        rem_s = rem_sec % 60
        water_text = f"💧 {rem_min:02d}:{rem_s:02d}"

        game_active = bool(self._current_game and self._game_start_ts)
        if game_active:
            played_min = int((time.time() - self._game_start_ts) // 60)
            limit_min = int(self.config.get("game_limit_minutes", 60))
            game_text = f"🎮 {played_min}m"
            game_warn = played_min >= limit_min
        else:
            game_text = ""
            game_warn = False

        font = QFont("Microsoft JhengHei", 8, QFont.Weight.Bold)
        p.setFont(font)
        fm = p.fontMetrics()

        pills = []
        w_accent = QColor("#5FC8F2") if (self._mood == "water" or rem_min < 3) else QColor("#9BB2C8")
        pills.append((water_text, w_accent))
        if game_active:
            g_accent = QColor("#FF6E40") if (self._mood == "game" or game_warn) else QColor("#F09D58")
            pills.append((game_text, g_accent))

        pad_x = 8
        pill_h = 20
        gap = 6
        widths = [fm.horizontalAdvance(t) + pad_x * 2 for t, _ in pills]
        total_w = sum(widths) + gap * (len(pills) - 1)
        x = (self.width() - total_w) / 2.0
        y = top_y + 4

        for (label, accent), pw in zip(pills, widths):
            rect = QRectF(x, y, pw, pill_h)
            p.setBrush(QColor(22, 24, 32, 218))
            p.setPen(QPen(accent, 1.3))
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(QColor("#F4F1EC"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            x += pw + gap

    def _draw_ashley_chibi(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        scale: float,
        phase: float,
        is_remind: bool,
        is_water: bool = False,
        is_game: bool = False,
        bounce_t: float = 0.0,
    ) -> None:
        p.save()
        p.translate(cx, cy)

        # 呼吸縮放 + 點擊彈性擠壓
        breath = math.sin(phase * 0.9) * 0.018
        sx = scale * (1.0 - breath * 0.65)
        sy = scale * (1.0 + breath)
        if bounce_t > 0.0:
            sq = math.sin(bounce_t * math.pi) * 0.06
            sx *= 1.0 - sq * 0.5
            sy *= 1.0 + sq
        p.scale(sx, sy)

        # 腳下柔和投影（隨高度微調）
        p.setPen(Qt.PenStyle.NoPen)
        shadow_alpha = 46 if is_remind else 60
        p.setBrush(QColor(0, 0, 0, shadow_alpha))
        p.drawEllipse(QRectF(-34, 62, 68, 12))

        # 背後柔光光環（喝水→冰藍水光，平時/遊戲提醒→餘燼金橙）
        if is_water:
            glow_rgba = QColor(95, 196, 240, 88)
        elif is_game:
            glow_rgba = QColor(255, 104, 58, 95)
        else:
            glow_rgba = QColor(238, 128, 62, 72)
        glow = QRadialGradient(0, -4, 78)
        glow.setColorAt(0.0, glow_rgba)
        glow.setColorAt(0.6, QColor(glow_rgba.red(), glow_rgba.green(), glow_rgba.blue(), 22))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(glow)
        p.drawEllipse(QRectF(-78, -82, 156, 156))

        # 漂浮餘燼火花 / 水滴粒子（緩慢上浮淡出）
        for i, (bx, speed, r_base) in enumerate(((-54, 0.35, 3.8), (-42, 0.5, 2.6), (52, 0.42, 3.5), (40, 0.31, 2.4), (20, 0.47, 2.2))):
            prog = (phase * 0.14 * speed * 3.0 + i * 0.23) % 1.0
            py_part = 38 - prog * 105
            px_part = bx + math.sin(phase * 1.1 + i * 2.0) * 5.0
            alpha = int(math.sin(prog * math.pi) * 220)
            if is_water:
                p.setBrush(QColor(135, 215, 250, alpha))
                drop = QPainterPath()
                drop.moveTo(px_part, py_part - r_base * 1.5)
                drop.quadTo(px_part + r_base, py_part, px_part, py_part + r_base)
                drop.quadTo(px_part - r_base, py_part, px_part, py_part - r_base * 1.5)
                p.drawPath(drop)
            else:
                spark_col = QColor(255, 196, 108, alpha) if i % 2 == 0 else QColor(246, 118, 56, alpha)
                p.setBrush(spark_col)
                r = r_base * (1.0 - prog * 0.35)
                p.drawEllipse(QRectF(px_part - r, py_part - r, r * 2, r * 2))

        # 小巧的搖擺角度（頭部＋上身輕晃）
        sway_deg = math.sin(phase * 0.45) * 1.8
        if is_remind:
            sway_deg += math.sin(phase * 2.6) * 2.8
        p.rotate(sway_deg)

        # ── 後髮（灰燼銀白長髮 + 柔和漸層與髮尾擺動） ──
        hair_sway = math.sin(phase * 0.9 - 0.6) * 3.0
        hair_grad = QLinearGradient(0, -64, 0, 58)
        hair_grad.setColorAt(0.0, QColor("#EFF1F6"))
        hair_grad.setColorAt(0.45, QColor("#CBD0DA"))
        hair_grad.setColorAt(0.82, QColor("#959BA9"))
        hair_grad.setColorAt(1.0, QColor("#6E7484"))

        p.setBrush(hair_grad)
        p.setPen(QPen(QColor("#474C59"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        back_hair = QPainterPath()
        back_hair.moveTo(-40, -24)
        back_hair.cubicTo(-58, 4, -56 + hair_sway, 34, -44 + hair_sway, 56)
        back_hair.quadTo(-26, 52, -18, 58)
        back_hair.quadTo(0, 48, 18, 58)
        back_hair.quadTo(26, 52, 44 + hair_sway, 56)
        back_hair.cubicTo(56 + hair_sway, 34, 58, 4, 40, -24)
        back_hair.closeSubpath()
        p.drawPath(back_hair)

        # 後髮內層陰影
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(68, 73, 88, 65))
        p.drawEllipse(QRectF(-28, 6, 56, 36))

        # ── 小腳與瑪莉珍鞋 ──
        p.setPen(QPen(QColor("#242630"), 1.6))
        p.setBrush(QColor("#F7E6DF"))
        p.drawRoundedRect(QRectF(-13, 52, 8, 12), 3, 3)
        p.drawRoundedRect(QRectF(5, 52, 8, 12), 3, 3)
        p.setBrush(QColor("#252834"))
        p.drawEllipse(QRectF(-15.5, 59, 13, 7.5))
        p.drawEllipse(QRectF(2.5, 59, 13, 7.5))

        # ── 維多利亞灰姑娘洋裝（雙層蕾絲裙擺 + 餘燼金邊） ──
        # 下層白銀蕾絲襯裙
        p.setBrush(QColor("#ECEEF5"))
        p.setPen(QPen(QColor("#5C6273"), 1.5))
        petticoat = QPainterPath()
        petticoat.moveTo(-27, 47)
        for i in range(-27, 27, 9):
            petticoat.quadTo(i + 4.5, 60, i + 9, 53)
        petticoat.lineTo(27, 47)
        petticoat.closeSubpath()
        p.drawPath(petticoat)

        # 主裙身
        dress_grad = QLinearGradient(0, 12, 0, 56)
        dress_grad.setColorAt(0.0, QColor("#434A61"))
        dress_grad.setColorAt(0.55, QColor("#2D3244"))
        dress_grad.setColorAt(1.0, QColor("#1D202C"))
        p.setBrush(dress_grad)
        p.setPen(QPen(QColor("#181A24"), 1.9))
        dress = QPainterPath()
        dress.moveTo(-14, 15)
        dress.lineTo(14, 15)
        dress.cubicTo(22, 28, 36, 40, 32, 53)
        dress.quadTo(0, 59, -32, 53)
        dress.cubicTo(-36, 40, -22, 28, -14, 15)
        dress.closeSubpath()
        p.drawPath(dress)

        # 裙擺餘燼金線飾紋
        p.setPen(QPen(QColor("#F3A962"), 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        hem = QPainterPath()
        hem.moveTo(-29, 48)
        hem.quadTo(0, 54, 29, 48)
        p.drawPath(hem)

        # 白色摺邊領口與小小銀白圍裙片
        p.setPen(QPen(QColor("#6E7484"), 1.2))
        p.setBrush(QColor("#F4F5FA"))
        collar = QPainterPath()
        collar.moveTo(-15, 14)
        collar.quadTo(-8, 25, 0, 27)
        collar.quadTo(8, 25, 15, 14)
        collar.lineTo(10, 13)
        collar.quadTo(0, 19, -10, 13)
        collar.closeSubpath()
        p.drawPath(collar)

        # 領結與餘燼火晶胸針
        p.setBrush(QColor("#2E3346"))
        p.setPen(QPen(QColor("#1B1D26"), 1.1))
        ribbon = QPainterPath()
        ribbon.moveTo(0, 22)
        ribbon.lineTo(-10, 29)
        ribbon.lineTo(-4, 33)
        ribbon.lineTo(0, 26)
        ribbon.lineTo(4, 33)
        ribbon.lineTo(10, 29)
        ribbon.closeSubpath()
        p.drawPath(ribbon)

        # 寶石光暈 + 橙紅寶石
        p.setPen(Qt.PenStyle.NoPen)
        gem_glow = QRadialGradient(0, 22, 10)
        gem_glow.setColorAt(0.0, QColor(255, 150, 72, 180))
        gem_glow.setColorAt(1.0, QColor(255, 150, 72, 0))
        p.setBrush(gem_glow)
        p.drawEllipse(QRectF(-10, 12, 20, 20))
        p.setBrush(QColor("#F26C38"))
        p.setPen(QPen(QColor("#FFE0A3"), 1.3))
        p.drawEllipse(QRectF(-4.2, 17.8, 8.4, 8.4))

        # ── 雙手與提醒小道具 ──
        wave_y = math.sin(phase * 2.2) * 3.0 if is_remind else math.sin(phase * 0.9) * 1.0
        # 蓬蓬袖
        p.setBrush(QColor("#3E445A"))
        p.setPen(QPen(QColor("#1A1C26"), 1.6))
        p.drawEllipse(QRectF(-27, 17, 13, 15))
        p.drawEllipse(QRectF(14, 17, 13, 15))
        # 小手
        p.setBrush(QColor("#FCEBE3"))
        p.setPen(QPen(QColor("#6E5854"), 1.3))
        p.drawEllipse(QRectF(-27, 29 + wave_y * 0.5, 9, 9))
        right_hand_y = 24 - wave_y if is_remind else 29 - wave_y * 0.5
        p.drawEllipse(QRectF(18, right_hand_y, 9, 9))

        # 提醒喝水時右手舉起小水杯！
        if is_water:
            cup_x, cup_y = 26, right_hand_y - 12
            p.setBrush(QColor(175, 228, 252, 235))
            p.setPen(QPen(QColor("#4C88B0"), 1.4))
            p.drawRoundedRect(QRectF(cup_x, cup_y, 11, 14), 2.5, 2.5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(95, 185, 235, 220))
            p.drawRect(QRectF(cup_x + 1.5, cup_y + 5.5, 8, 7))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRect(QRectF(cup_x + 2.2, cup_y + 2.0, 2.0, 10.0))
        elif is_game:
            # 提醒休息時右手舉起小餘燼星火
            fx, fy = 26, right_hand_y - 10
            f_glow = QRadialGradient(fx, fy, 11)
            f_glow.setColorAt(0.0, QColor(255, 200, 100, 240))
            f_glow.setColorAt(1.0, QColor(255, 90, 40, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(f_glow)
            p.drawEllipse(QRectF(fx - 11, fy - 11, 22, 22))
            flame = QPainterPath()
            flame.moveTo(fx, fy - 9)
            flame.quadTo(fx + 7, fy - 1, fx, fy + 6)
            flame.quadTo(fx - 7, fy - 1, fx, fy - 9)
            p.setBrush(QColor("#FF7A38"))
            p.drawPath(flame)

        # ── 頭部與臉龐 ──
        face_grad = QLinearGradient(0, -48, 0, 18)
        face_grad.setColorAt(0.0, QColor("#FFF3EC"))
        face_grad.setColorAt(1.0, QColor("#F8DFD4"))
        p.setBrush(face_grad)
        p.setPen(QPen(QColor("#6C534E"), 1.9))
        face = QPainterPath()
        face.moveTo(-32, -26)
        face.cubicTo(-35, -49, 35, -49, 32, -26)
        face.cubicTo(34, 2, 16, 16, 0, 17)
        face.cubicTo(-16, 16, -34, 2, -32, -26)
        face.closeSubpath()
        p.drawPath(face)

        # 腮紅 + 可愛小斜線
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(246, 142, 134, 92))
        p.drawEllipse(QRectF(-25, -4, 13, 6.5))
        p.drawEllipse(QRectF(12, -4, 13, 6.5))
        p.setPen(QPen(QColor(232, 120, 112, 120), 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for bx in (-21, -17, 16, 20):
            p.drawLine(QPoint(bx, -2), QPoint(bx - 1, 1))

        # ── 眼睛（琥珀餘燼瞳 + 纖長睫毛 + 菱形微光） ──
        blink = abs(math.sin(phase * 0.23)) < 0.045 and not is_remind
        if blink:
            p.setPen(QPen(QColor("#3E2E2E"), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(QRectF(-20, -16, 12, 8), 0, -180 * 16)
            p.drawArc(QRectF(8, -16, 12, 8), 0, -180 * 16)
        else:
            for side, ex in ((-1, -14), (1, 14)):
                # 眼白底
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FFFFFF"))
                p.drawEllipse(QRectF(ex - 7.5, -21, 15, 17))

                # 瞳孔漸層
                eye_grad = QLinearGradient(ex, -21, ex, -4)
                eye_grad.setColorAt(0.0, QColor("#361E19"))
                eye_grad.setColorAt(0.45, QColor("#C65B2B"))
                eye_grad.setColorAt(0.8, QColor("#F59A42"))
                eye_grad.setColorAt(1.0, QColor("#FFE08A"))
                p.setBrush(eye_grad)
                p.setPen(QPen(QColor("#2B1A16"), 1.2))
                p.drawEllipse(QRectF(ex - 6.6, -20.5, 13.2, 16))

                # 深色瞳仁
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#2D1814"))
                p.drawEllipse(QRectF(ex - 2.6, -15.5, 5.2, 6.2))

                # 上眼皮厚睫毛
                p.setPen(QPen(QColor("#2F2323"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                lash = QPainterPath()
                lash.moveTo(ex - 8.2 * side, -16)
                lash.quadTo(ex, -23.5, ex + 8.0 * side, -17.5)
                p.drawPath(lash)

                # 高光（大圓＋小圓）
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FFFFFF"))
                p.drawEllipse(QRectF(ex - 3.9, -18.6, 4.7, 4.7))
                p.drawEllipse(QRectF(ex + 1.4, -10.0, 2.3, 2.3))

        # 眉毛（提醒時微微認真皺起）
        p.setPen(QPen(QColor("#7D8291"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if is_remind:
            p.drawLine(QPoint(-20, -26), QPoint(-10, -24))
            p.drawLine(QPoint(10, -24), QPoint(20, -26))
        else:
            p.drawLine(QPoint(-19, -25), QPoint(-10, -26))
            p.drawLine(QPoint(10, -26), QPoint(19, -25))

        # 嘴巴
        if is_remind:
            p.setPen(QPen(QColor("#7C4C46"), 1.7))
            p.setBrush(QColor("#E98E80"))
            p.drawEllipse(QRectF(-3.4, 0, 6.8, 5.6))
        else:
            p.setPen(QPen(QColor("#7A4E48"), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            mouth = QPainterPath()
            mouth.moveTo(-4.8, 1.5)
            mouth.quadTo(0, 6.0, 4.8, 1.5)
            p.drawPath(mouth)

        # ── 前髮劉海 + 臉側髮束 ──
        p.setBrush(hair_grad)
        p.setPen(QPen(QColor("#474C59"), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundJoin))

        bangs = QPainterPath()
        bangs.moveTo(-36, -20)
        bangs.cubicTo(-37, -56, -12, -62, 0, -61)
        bangs.cubicTo(12, -62, 37, -56, 36, -20)
        # 側邊垂落髮束
        bangs.cubicTo(39, -2, 36 + hair_sway * 0.4, 18, 29 + hair_sway * 0.5, 29)
        bangs.quadTo(28, 8, 25, -18)
        # 層次劉海
        bangs.quadTo(20, -14, 16, -28)
        bangs.quadTo(10, -12, 3, -29)
        bangs.quadTo(-4, -12, -11, -28)
        bangs.quadTo(-18, -14, -24, -23)
        # 左側垂落髮束
        bangs.quadTo(-28, 8, -29 + hair_sway * 0.5, 29)
        bangs.cubicTo(-36 + hair_sway * 0.4, 18, -39, -2, -36, -20)
        bangs.closeSubpath()
        p.drawPath(bangs)

        # 天使光環高光（銀白髮絲光澤）
        p.setPen(QPen(QColor(255, 255, 255, 175), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        hl_left = QPainterPath()
        hl_left.moveTo(-22, -41)
        hl_left.quadTo(-12, -45, -4, -42)
        p.drawPath(hl_left)
        hl_right = QPainterPath()
        hl_right.moveTo(6, -42)
        hl_right.quadTo(15, -45, 23, -40)
        p.drawPath(hl_right)

        # ── 側邊維多利亞髮飾（深銀藍蝴蝶結 × 餘燼寶石 × 垂墜銀飾） ──
        p.setBrush(QColor("#363D52"))
        p.setPen(QPen(QColor("#1B1F2B"), 1.5))
        bow_l = QPainterPath()
        bow_l.moveTo(22, -41)
        bow_l.lineTo(13, -49)
        bow_l.lineTo(16, -34)
        bow_l.closeSubpath()
        p.drawPath(bow_l)
        bow_r = QPainterPath()
        bow_r.moveTo(22, -41)
        bow_r.lineTo(39, -49)
        bow_r.lineTo(35, -31)
        bow_r.closeSubpath()
        p.drawPath(bow_r)
        # 垂墜小銀鏈
        p.setPen(QPen(QColor("#DCE0EA"), 1.3))
        p.drawLine(QPoint(25, -36), QPoint(28 + int(hair_sway * 0.4), -25))
        p.setBrush(QColor("#F27C3A"))
        p.setPen(QPen(QColor("#FFE2A8"), 1.2))
        p.drawEllipse(QRectF(18.5, -44.5, 8.2, 8.2))

        p.restore()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    pet = AshleyDesktopPet()
    pet.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()