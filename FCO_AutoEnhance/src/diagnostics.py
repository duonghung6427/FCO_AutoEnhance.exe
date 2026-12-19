"""Chẩn đoán THỰC TẾ trên máy có game: đo từng backend capture theo từng trạng thái cửa sổ + thử input an toàn.

Kết quả là bằng chứng đo được (không phải giả định): chạy lần lượt khi game hiển thị / bị che / thu nhỏ rồi xem
bảng tổng hợp để biết phương pháp nào dùng được trong trạng thái nào.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np

from src import privilege
from src.input_controller import region_change
from src.screen_capture import CaptureError, CaptureState, ScreenCapture, is_frame_blank
from src.window_manager import WindowManager


@dataclass
class BackendProbe:
    backend: str
    available: bool
    unavailable_reason: str = ""
    tries: int = 0
    ok: int = 0
    blank: int = 0
    stale: int = 0
    max_age_s: float = 0.0
    distinct_updates: int = 0  # số lần nội dung ảnh thay đổi giữa các lần lấy
    avg_ms: float = 0.0
    size: str = ""
    errors: Dict[str, int] = field(default_factory=dict)
    verdict: str = ""

    @property
    def passed(self) -> bool:
        return self.available and self.tries > 0 and self.ok >= max(1, int(0.7 * self.tries)) and self.blank == 0


@dataclass
class ProbeReport:
    state: str
    window: str
    seconds: float
    backends: List[BackendProbe] = field(default_factory=list)
    timestamp: str = ""

    def to_text(self) -> str:
        lines = [f"=== Probe capture | trạng thái: {self.state} | {self.window} | {self.seconds:.1f}s ==="]
        for b in self.backends:
            if not b.available:
                lines.append(f"- {b.backend}: KHÔNG KHẢ DỤNG ({b.unavailable_reason})")
                continue
            errs = "; ".join(f"{m} (x{n})" for m, n in b.errors.items()) or "-"
            lines.append(
                f"- {b.backend}: {b.verdict} | ok {b.ok}/{b.tries} | đen {b.blank} | cũ {b.stale} | "
                f"tuổi tối đa {b.max_age_s:.1f}s | nội dung đổi {b.distinct_updates} lần | {b.avg_ms:.0f} ms | {b.size} | lỗi: {errs}"
            )
        return "\n".join(lines)


def run_capture_probe(
    capture: ScreenCapture,
    wm: WindowManager,
    hwnd: int,
    seconds: float = 3.0,
    interval: float = 0.25,
    sleep: Callable[[float], None] = time.sleep,
) -> ProbeReport:
    """Gọi trực tiếp từng backend (không qua cơ chế dự phòng) để biết backend nào dùng được ở trạng thái hiện tại."""
    info = wm.get_window_info(hwnd)
    if info is None:
        return ProbeReport("?", "cửa sổ không tồn tại", seconds, [], time.strftime("%Y-%m-%d %H:%M:%S"))
    state = capture.classify_state(info)
    report = ProbeReport(state.value, info.display_label, seconds, [], time.strftime("%Y-%m-%d %H:%M:%S"))
    stale_limit = float(capture.config.wgc_stale_seconds)
    for key in ("wgc", "printwindow", "screen"):
        be = capture.backend(key)
        ok, why = be.available()
        bp = BackendProbe(be.name, ok, why)
        report.backends.append(bp)
        if not ok:
            bp.verdict = "KHÔNG KHẢ DỤNG"
            continue
        prev: Optional[np.ndarray] = None
        total_ms = 0.0
        t_end = time.monotonic() + seconds
        while time.monotonic() < t_end:
            bp.tries += 1
            t0 = time.perf_counter()
            try:
                cur = wm.get_window_info(hwnd) or info
                bf = be.grab(cur, state, wm)
            except CaptureError as exc:
                bp.errors[str(exc)] = bp.errors.get(str(exc), 0) + 1
                sleep(interval)
                continue
            except Exception as exc:  # noqa: BLE001
                msg = f"{type(exc).__name__}: {exc}"
                bp.errors[msg] = bp.errors.get(msg, 0) + 1
                sleep(interval)
                continue
            total_ms += (time.perf_counter() - t0) * 1000
            bp.max_age_s = max(bp.max_age_s, bf.age_s)
            bp.size = f"{bf.frame.shape[1]}x{bf.frame.shape[0]}"
            if is_frame_blank(bf.frame):
                bp.blank += 1
            elif bf.age_s > stale_limit:
                bp.stale += 1
            else:
                bp.ok += 1
                if prev is not None and prev.shape == bf.frame.shape and region_change(prev, bf.frame) > 0.0005:
                    bp.distinct_updates += 1
                prev = bf.frame
            sleep(interval)
        bp.avg_ms = total_ms / max(1, bp.ok + bp.blank + bp.stale)
        if bp.passed:
            bp.verdict = "DÙNG ĐƯỢC" + ("" if bp.distinct_updates else " (nhưng nội dung không đổi - chưa chứng minh ảnh tươi)")
        elif bp.blank:
            bp.verdict = "KHÔNG ĐẠT (ảnh đen)"
        elif bp.stale:
            bp.verdict = "KHÔNG ĐẠT (không có frame mới)"
        else:
            bp.verdict = "KHÔNG ĐẠT (không lấy được ảnh)"
    return report


class ProbeMatrix:
    """Gom kết quả probe theo trạng thái để so sánh sau khi chạy ở 3 trạng thái."""

    def __init__(self) -> None:
        self.reports: Dict[str, ProbeReport] = {}

    def add(self, report: ProbeReport) -> None:
        self.reports[report.state] = report

    def to_text(self) -> str:
        if not self.reports:
            return "Chưa có kết quả probe."
        order = [CaptureState.NORMAL.value, CaptureState.OCCLUDED.value, CaptureState.MINIMIZED.value]
        names = ["WGC", "PrintWindow", "Screen"]
        lines = ["BẢNG ĐÁNH GIÁ CAPTURE (đo thực tế trên máy này)", "Backend       | " + " | ".join(
            (s if s in self.reports else f"{s} (chưa đo)") for s in order)]
        for n in names:
            cells = []
            for s in order:
                rep = self.reports.get(s)
                bp = next((b for b in rep.backends if b.backend == n), None) if rep else None
                cells.append("-" if bp is None else bp.verdict)
            lines.append(f"{n:<13} | " + " | ".join(cells))
        return "\n".join(lines)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({k: asdict(v) for k, v in self.reports.items()}, indent=2, ensure_ascii=False), encoding="utf-8"
        )


def environment_report(wm: WindowManager, process_name: str, title_keyword: str) -> str:
    """Báo cáo môi trường: quyền tool/game, PID, đường dẫn, cửa sổ - dùng cho nhật ký lỗi chi tiết."""
    lines: List[str] = []
    me = privilege.query_self()
    lines.append(f"Tool: PID {me.pid} | {me.level_text}")
    det = wm.detect_game(process_name, title_keyword)
    lines.append(det.message)
    for p in det.processes:
        pv = privilege.query_pid(p.pid)
        lines.append(f"  - PID {p.pid} (cha {p.parent_pid}) | {p.path or '(không đọc được đường dẫn, mã ' + str(p.path_error) + ')'} | {pv.level_text}")
    if det.selected_window is not None:
        lines.append(privilege.evaluate(me, privilege.query_pid(det.selected_window.pid)).message)
    return "\n".join(lines)
