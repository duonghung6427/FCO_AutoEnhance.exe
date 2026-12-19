"""Giao diện chính FCO Auto Enhance (PySide6, tiếng Việt).

Mọi thao tác nặng (capture, nhận diện, chẩn đoán) chạy ở thread nền; UI chỉ nhận tín hiệu cập nhật.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from src import __version__, win32api
from src.card_recognition import CardRecognition, RecognitionSnapshot
from src.config import AppConfig
from src.diagnostics import ProbeMatrix, environment_report, run_capture_probe
from src.input_controller import InputController
from src.logger import CallbackLogHandler
from src.monitor import GameMonitor, MonitorUpdate
from src.paths import logs_dir, user_config_path
from src.screen_capture import ScreenCapture
from src.window_manager import WindowManager
from src.workflow import EnhancementWorkflow, WorkflowStats

OK_COLOR, BAD_COLOR, WARN_COLOR, DIM_COLOR = "#2e9e5b", "#d64545", "#d9972b", "#8a8f98"


def _bgr_to_pixmap(img: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    qimg = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


class StatusLabel(QLabel):
    """Nhãn trạng thái có màu."""

    def set_state(self, text: str, color: str = DIM_COLOR) -> None:
        self.setText(text)
        self.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.setWordWrap(True)


class MainWindow(QWidget):
    update_signal = Signal(object)
    log_signal = Signal(str, int)
    finished_signal = Signal(object)
    probe_signal = Signal(str)

    def __init__(self, config: AppConfig, logger: logging.Logger, config_path: Optional[Path] = None) -> None:
        super().__init__()
        self.config = config
        self.config_path = config_path or user_config_path()
        self.logger = logger
        self.setWindowTitle(f"FCO Auto Enhance v{__version__} - Tự động nâng cấp FC Online")
        self.resize(1280, 860)

        self.wm = WindowManager()
        self.capture = ScreenCapture(self.wm, config.capture, logger)
        self.recognition = CardRecognition(config, logger=logger)
        self.input = InputController(self.wm, config.input, logger)
        self.workflow = EnhancementWorkflow(
            config, self.capture, self.recognition, self.input, logger,
            on_snapshot=self._on_workflow_snapshot, on_finished=lambda st: self.finished_signal.emit(st),
        )
        self.monitor = GameMonitor(
            config, self.wm, self.capture, self.recognition, lambda u: self.update_signal.emit(u),
            own_hwnd=lambda: int(self.winId()), logger=logger,
        )
        self.matrix = ProbeMatrix()
        self._last_update: Optional[MonitorUpdate] = None
        self._f12_down = False

        self._build_ui()
        self._wire_logging()
        self.update_signal.connect(self._on_update)
        self.log_signal.connect(self._append_log)
        self.finished_signal.connect(self._on_finished)
        self.probe_signal.connect(self._append_plain)

        self._hotkey_timer = QTimer(self)
        self._hotkey_timer.timeout.connect(self._poll_hotkey)
        self._hotkey_timer.start(100)

        self.logger.info("Khởi động FCO Auto Enhance v%s. Thư mục dữ liệu: %s", __version__, logs_dir().parent)
        self.monitor.start()

    # ------------------------------------------------------------ dựng UI
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        left = QVBoxLayout()
        right = QVBoxLayout()
        root.addLayout(left, 0)
        root.addLayout(right, 1)

        # Trạng thái
        gs = QGroupBox("Trạng thái")
        fs = QFormLayout(gs)
        self.lbl_game = StatusLabel()
        self.lbl_proc = StatusLabel()
        self.lbl_admin = StatusLabel()
        self.lbl_capture = StatusLabel()
        self.lbl_recog = StatusLabel()
        for name, w in (("Kết nối game:", self.lbl_game), ("PID / tiến trình:", self.lbl_proc),
                        ("Quyền Administrator:", self.lbl_admin), ("Capture:", self.lbl_capture),
                        ("Nhận diện:", self.lbl_recog)):
            fs.addRow(name, w)
        for w in (self.lbl_game, self.lbl_proc, self.lbl_admin, self.lbl_capture, self.lbl_recog):
            w.set_state("Đang dò tìm...")
        left.addWidget(gs)

        # Kết nối
        gc = QGroupBox("Kết nối game")
        fc = QFormLayout(gc)
        self.ed_process = QLineEdit(self.config.process_name)
        self.cb_window = QComboBox()
        self.cb_window.addItem("Tự động (theo tiến trình)", 0)
        btn_list = QPushButton("Liệt kê tất cả cửa sổ")
        btn_list.clicked.connect(self._list_windows)
        btn_auto = QPushButton("Dùng chế độ tự động")
        btn_auto.clicked.connect(self._use_auto)
        self.cb_window.activated.connect(self._window_chosen)
        fc.addRow("Tên tiến trình:", self.ed_process)
        fc.addRow("Cửa sổ:", self.cb_window)
        row = QHBoxLayout()
        row.addWidget(btn_list)
        row.addWidget(btn_auto)
        fc.addRow(row)
        left.addWidget(gc)

        # Cấu hình
        gcfg = QGroupBox("Cấu hình")
        fcfg = QFormLayout(gcfg)
        self.sp_target = QSpinBox(); self.sp_target.setRange(2, 13); self.sp_target.setValue(self.config.target.target_grade)
        self.sp_attempts = QSpinBox(); self.sp_attempts.setRange(1, 1000); self.sp_attempts.setValue(self.config.stop.max_attempts)
        self.sp_slots = QSpinBox(); self.sp_slots.setRange(1, 5); self.sp_slots.setValue(self.config.material.slots_per_attempt)
        self.sp_fail = QSpinBox(); self.sp_fail.setRange(1, 50); self.sp_fail.setValue(self.config.stop.max_consecutive_failures)
        self.cb_mode = QComboBox()
        for label, key in (("Tự động (WGC → PrintWindow → Màn hình)", "auto"), ("Chỉ WGC", "wgc"),
                           ("Chỉ PrintWindow", "printwindow"), ("Chỉ chụp màn hình", "screen")):
            self.cb_mode.addItem(label, key)
        self.cb_mode.setCurrentIndex(max(0, self.cb_mode.findData(self.config.capture.mode)))
        self.chk_restore = QCheckBox("Khôi phục cửa sổ đang thu nhỏ (không giành focus)")
        self.chk_restore.setChecked(self.config.capture.minimized_policy == "restore_no_activate")
        self.chk_debug = QCheckBox("Lưu ảnh debug khi click")
        self.chk_debug.setChecked(self.config.save_debug_frames)
        fcfg.addRow("Cấp mục tiêu (+):", self.sp_target)
        fcfg.addRow("Số lần tối đa:", self.sp_attempts)
        fcfg.addRow("Phôi mỗi lần:", self.sp_slots)
        fcfg.addRow("Thất bại liên tiếp tối đa:", self.sp_fail)
        fcfg.addRow("Phương pháp capture:", self.cb_mode)
        fcfg.addRow(self.chk_restore)
        fcfg.addRow(self.chk_debug)
        left.addWidget(gcfg)

        # Điều khiển
        gb = QGroupBox("Điều khiển")
        vb = QVBoxLayout(gb)
        self.btn_start = QPushButton("▶  Start")
        self.btn_stop = QPushButton("■  Stop")
        self.btn_emergency = QPushButton("⛔  EMERGENCY STOP (F12)")
        self.btn_start.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_emergency.clicked.connect(self._emergency)
        self.btn_stop.setEnabled(False)
        self.btn_emergency.setStyleSheet("background:#a02222;color:white;font-weight:700;padding:6px;")
        self.btn_start.setStyleSheet("background:#1f7a46;color:white;font-weight:700;padding:6px;")
        for b in (self.btn_start, self.btn_stop, self.btn_emergency):
            vb.addWidget(b)
        self.btn_probe = QPushButton("Chẩn đoán Capture (trạng thái hiện tại)")
        self.btn_probe.clicked.connect(self._run_probe)
        self.btn_hover = QPushButton("Kiểm tra Input (rê chuột nền, không click)")
        self.btn_hover.clicked.connect(self._run_hover_probe)
        self.btn_env = QPushButton("Báo cáo môi trường / quyền")
        self.btn_env.clicked.connect(self._run_env_report)
        for b in (self.btn_probe, self.btn_hover, self.btn_env):
            vb.addWidget(b)
        left.addWidget(gb)
        left.addStretch(1)

        # Preview + kết quả
        self.lbl_preview = QLabel("Đang chờ khung hình từ game...")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setMinimumSize(640, 360)
        self.lbl_preview.setStyleSheet("background:#15171b;color:#8a8f98;border:1px solid #333;")
        right.addWidget(self.lbl_preview, 3)

        self.txt_result = QPlainTextEdit(); self.txt_result.setReadOnly(True); self.txt_result.setMaximumHeight(150)
        self.txt_result.setFont(QFont("Consolas", 9))
        right.addWidget(QLabel("Kết quả nhận diện:"))
        right.addWidget(self.txt_result)
        self.lbl_stats = QLabel("Thống kê: -")
        right.addWidget(self.lbl_stats)
        self.txt_log = QPlainTextEdit(); self.txt_log.setReadOnly(True); self.txt_log.setMaximumBlockCount(2000)
        self.txt_log.setFont(QFont("Consolas", 9))
        right.addWidget(QLabel("Nhật ký hoạt động:"))
        right.addWidget(self.txt_log, 2)

    def _wire_logging(self) -> None:
        handler = CallbackLogHandler(lambda msg, lvl: self.log_signal.emit(msg, lvl))
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S"))
        self.logger.addHandler(handler)
        self._log_handler = handler

    # ------------------------------------------------------------ log
    def _append_log(self, msg: str, level: int) -> None:
        color = "#e05555" if level >= logging.ERROR else "#d9972b" if level >= logging.WARNING else "#c8ccd2"
        self.txt_log.appendHtml(f'<span style="color:{color}">{msg.replace("<", "&lt;")}</span>')
        self.txt_log.moveCursor(QTextCursor.MoveOperation.End)

    def _append_plain(self, text: str) -> None:
        for line in text.splitlines():
            self.txt_log.appendPlainText(line)

    # ------------------------------------------------------------ cập nhật từ monitor
    def _on_update(self, u: MonitorUpdate) -> None:
        self._last_update = u
        det, win, adm, cap, snap = u.detection, u.window, u.admin, u.capture, u.snapshot

        if win is None:
            self.lbl_game.set_state("CHƯA KẾT NỐI: " + (det.message if det else "đang dò tìm"), BAD_COLOR)
            self.lbl_proc.set_state("-", DIM_COLOR)
            self.lbl_admin.set_state("-", DIM_COLOR)
            self.lbl_capture.set_state("Không có cửa sổ để capture", DIM_COLOR)
        else:
            state = "THU NHỎ" if win.is_minimized else f"{win.client_width}x{win.client_height}"
            self.lbl_game.set_state(f"ĐÃ KẾT NỐI: [{win.title}] {state} (HWND {win.hwnd})", OK_COLOR if not win.is_minimized else WARN_COLOR)
            pids = det.pids if det else [win.pid]
            aux = f" | tiến trình phụ: {det.auxiliary_pids}" if det and det.auxiliary_pids else ""
            path = next((p.path for p in (det.processes if det else []) if p.pid == win.pid and p.path), "")
            self.lbl_proc.set_state(f"{win.process_name} PID {win.pid} (tất cả: {pids}){aux}\n{path}", OK_COLOR)
            if adm is not None:
                color = BAD_COLOR if adm.blocked else (OK_COLOR if adm.verified else WARN_COLOR)
                self.lbl_admin.set_state(adm.message, color)
            if cap is not None:
                color = OK_COLOR if cap.ok else BAD_COLOR
                extra = f"\n{u.capture_status}" if u.capture_status else ""
                self.lbl_capture.set_state(cap.summary + extra, color)

        if snap is not None:
            self.lbl_recog.set_state(snap.status_text + (f"\n{snap.note}" if snap.note else ""),
                                     OK_COLOR if snap.is_confident else BAD_COLOR)
            self._show_result(snap)
        if u.preview is not None:
            pm = _bgr_to_pixmap(u.preview)
            self.lbl_preview.setPixmap(pm.scaled(self.lbl_preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))

    def _show_result(self, s: RecognitionSnapshot) -> None:
        lines = [
            f"Giao diện : {s.screen_mode.value}",
            f"Trạng thái: {s.state.value}",
            f"Tin cậy   : {s.overall_confidence:.0%} (mốc neo {s.anchor_score:.2f}, tỉ lệ x{s.layout_scale:.2f}) "
            f"-> {'THÀNH CÔNG' if s.is_confident else 'THẤT BẠI'}",
            f"Bằng chứng: {s.evidence}  | gạch chân tab: {s.tab_scores}",
            f"OVR thẻ: {s.target_ovr}  Cấp thẻ: {s.target_grade}  Phôi: {s.material_count}/{s.material_max}  "
            f"Nút: {'sáng' if s.button_active else 'xám' if s.button_active is not None else '?'} (S={s.button_saturation})",
        ]
        for d in s.detections:
            if d.value_text:
                lines.append(f"  • {d.label}: {d.value_text} ({d.confidence:.0%})")
        if s.note:
            lines.append(f"Ghi chú: {s.note}")
        self.txt_result.setPlainText("\n".join(lines))

    def _on_workflow_snapshot(self, res, snap) -> None:  # type: ignore[no-untyped-def]
        self.monitor.feed_snapshot(snap)

    # ------------------------------------------------------------ chọn cửa sổ
    def _list_windows(self) -> None:
        self.cb_window.blockSignals(True)
        self.cb_window.clear()
        self.cb_window.addItem("Tự động (theo tiến trình)", 0)
        for w in self.wm.list_windows(min_width=200, min_height=150):
            if w.hwnd != int(self.winId()):
                self.cb_window.addItem(w.display_label, w.hwnd)
        self.cb_window.blockSignals(False)
        self.logger.info("Đã liệt kê %d cửa sổ. Chọn thủ công nếu tự động không đúng.", self.cb_window.count() - 1)

    def _window_chosen(self, _idx: int) -> None:
        hwnd = int(self.cb_window.currentData() or 0)
        self.monitor.force_window(hwnd or None)
        self.logger.info("Chọn cửa sổ: %s", "tự động" if not hwnd else self.cb_window.currentText())

    def _use_auto(self) -> None:
        self.cb_window.setCurrentIndex(0)
        self.monitor.force_window(None)

    # ------------------------------------------------------------ cấu hình
    def _apply_config(self) -> None:
        c = self.config
        c.process_name = self.ed_process.text().strip() or "fczf.exe"
        c.target.target_grade = self.sp_target.value()
        c.stop.max_attempts = self.sp_attempts.value()
        c.material.slots_per_attempt = self.sp_slots.value()
        c.stop.max_consecutive_failures = self.sp_fail.value()
        c.capture.mode = str(self.cb_mode.currentData())
        c.capture.minimized_policy = "restore_no_activate" if self.chk_restore.isChecked() else "report"
        c.save_debug_frames = self.chk_debug.isChecked()

    # ------------------------------------------------------------ điều khiển
    def _start(self) -> None:
        self._apply_config()
        u = self._last_update
        if not u or not u.window or self.monitor.current_hwnd is None:
            QMessageBox.warning(self, "Chưa kết nối", "Chưa tìm thấy cửa sổ game. Hãy mở FC Online rồi thử lại.")
            return
        if u.admin is not None and u.admin.blocked:
            QMessageBox.critical(self, "Thiếu quyền (đã xác minh)", u.admin.message)
            return
        if u.window.is_minimized and self.config.capture.minimized_policy == "report":
            if QMessageBox.question(
                self, "Game đang thu nhỏ",
                "Cửa sổ game đang thu nhỏ: không capture được frame mới và không thể gửi input. Vẫn bắt đầu?"
            ) != QMessageBox.StandardButton.Yes:
                return
        self.workflow.start(self.monitor.current_hwnd)
        self.monitor.set_workflow_active(True)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)

    def _stop(self) -> None:
        self.workflow.stop()

    def _emergency(self) -> None:
        self.workflow.emergency_stop()

    def _poll_hotkey(self) -> None:
        down = win32api.is_key_down(win32api.VK_F12)
        if down and not self._f12_down:
            self.logger.critical("Phím nóng F12 -> EMERGENCY STOP")
            self.workflow.emergency_stop()
        self._f12_down = down

    def _on_finished(self, st: WorkflowStats) -> None:
        self.monitor.set_workflow_active(False)
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.lbl_stats.setText(
            f"Thống kê: {st.attempts} lần | thành công {st.successes} | thất bại {st.failures} | "
            f"không rõ {st.unknown_outcomes} | chưa xác nhận {st.unconfirmed_clicks} | Lý do dừng: {st.stop_reason}"
        )

    # ------------------------------------------------------------ chẩn đoán (thread nền)
    def _need_hwnd(self) -> Optional[int]:
        hwnd = self.monitor.current_hwnd
        if hwnd is None:
            QMessageBox.information(self, "Chưa kết nối", "Chưa có cửa sổ game để chẩn đoán.")
        return hwnd

    def _run_probe(self) -> None:
        hwnd = self._need_hwnd()
        if hwnd is None:
            return
        self._apply_config()
        self.btn_probe.setEnabled(False)
        self.logger.info("Bắt đầu probe capture (~10 giây). Giữ nguyên trạng thái cửa sổ cần đo.")

        def work() -> None:
            try:
                rep = run_capture_probe(self.capture, self.wm, hwnd, seconds=3.0)
                self.matrix.add(rep)
                self.matrix.save(logs_dir() / "capture_probe.json")
                self.probe_signal.emit(rep.to_text() + "\n\n" + self.matrix.to_text())
            except Exception as exc:  # noqa: BLE001
                self.probe_signal.emit(f"Probe lỗi: {type(exc).__name__}: {exc}")
            finally:
                QTimer.singleShot(0, lambda: self.btn_probe.setEnabled(True))

        threading.Thread(target=work, name="FCO-Probe", daemon=True).start()

    def _run_hover_probe(self) -> None:
        hwnd = self._need_hwnd()
        snap = self._last_update.snapshot if self._last_update else None
        if hwnd is None:
            return
        if snap is None or not snap.enhance_button_box or not snap.anchored:
            QMessageBox.information(self, "Chưa nhận diện", "Cần nhận diện được giao diện (mốc neo) trước khi thử input.")
            return
        box = snap.enhance_button_box

        def work() -> None:
            reacted, msg = self.input.probe_hover(hwnd, box, lambda: self.capture.capture_client(hwnd))
            self.probe_signal.emit("Kiểm tra input (hover, không click): " + msg)

        threading.Thread(target=work, name="FCO-HoverProbe", daemon=True).start()

    def _run_env_report(self) -> None:
        self._apply_config()
        threading.Thread(
            target=lambda: self.probe_signal.emit(
                environment_report(self.wm, self.config.process_name, self.config.window_title_keyword)),
            daemon=True,
        ).start()

    # ------------------------------------------------------------ đóng
    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.workflow.emergency_stop() if self.workflow.is_running else None
        self.workflow.join(2.0)
        self.monitor.stop()
        self.capture.release()
        self._apply_config()
        try:
            self.config.save(self.config_path)
        except OSError as exc:
            self.logger.warning("Không lưu được cấu hình: %s", exc)
        self.logger.removeHandler(self._log_handler)
        super().closeEvent(event)
