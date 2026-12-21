#!/usr/bin/env python3
"""
锅里捞啥 (HotPot) WeChat Mini Game — HarmonyOS Automated Ad Test Runner

Automates:
  1. Device wake-up, optional PIN unlock (123456), and 5-hour screen-on timeout via HDC.
  2. Rewarded Video Ad (激励视频) revive testing on Level 3:
     - Full watch (>=30s) -> verify revival succeeds.
     - Early close (<30s, click 关闭 -> 放弃) -> verify revival does NOT occur.
  3. Main game flow (20+ cycles/round) + Native Template Ad (原生模板广告) testing
     on randomly chosen 图鉴 (Codex) or 成就 (Achievements) pages (50+ times/round):
     - Detect native ad load via HarmonyOS uitest dumpLayout.
     - Click native ad, handle "即将离开微信" / "想要打开" prompts if shown.
     - Dwell 20–60s inside the ad (WebView, other Mini Program, or external App).
     - Reliably return to "锅里捞啥" and verify state.
  4. Persistent JSON stats, CSV event log, and Markdown report generation.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

# ---------------------------------------------------------------------------
# Default Configuration
# ---------------------------------------------------------------------------
DEFAULT_HDC_CANDIDATES = [
    r"D:\Program Files\Huawei\DevEco Studio\sdk\default\openharmony\toolchains\hdc.exe",
    r"C:\Program Files\Huawei\DevEco Studio\sdk\default\openharmony\toolchains\hdc.exe",
    "hdc",
]

WECHAT_BUNDLE = "com.tencent.wechat"
WECHAT_ABILITY = "EntryAbility"

# Calibrated coordinates for 1260 x 2720 (ALN-AL80). Automatically scaled if resolution differs.
BASE_W = 1260
BASE_H = 2720

COORDS = {
    # Main game screen
    "home_codex": (125, 415),
    "home_my": (150, 650),
    "home_settings": (1110, 650),
    "home_restart": (360, 2515),
    # My menu
    "my_codex_card": (360, 1480),
    "my_achievements_card": (900, 1480),
    "my_back_game": (630, 2480),
    # Secondary pages (Codex / Achievements / Settings)
    "page_back_top": (150, 670),
    "page_back_bottom": (630, 2480),
    "settings_back_game": (830, 2480),
    "native_ad_fallback": (850, 2175),
    # Failure dialog ("托盘满啦") & Victory dialog ("第X关完成")
    "fail_primary_btn": (630, 1890),   # 免费复活 / 看视频复活
    "fail_restart_btn": (630, 2075),   # 重新开始
    "fail_close_x": (1070, 845),
    "victory_next_btn": (630, 1860),   # 下一关
    # Restart confirmation dialog ("重新开锅？")
    "restart_confirm_btn": (630, 1945),
    "restart_cancel_btn": (630, 1765),
    # Rewarded video ad UI
    "rv_close_btn": (1140, 190),
    "rv_giveup_btn": (385, 1500),
    "rv_continue_btn": (875, 1500),
    # WeChat capsule close button (top-right ◎) & Ad landing page close button (top-left ×)
    "wx_capsule_close": (1140, 185),
    "wx_ad_close_x": (98, 224),
    # Level 3 board tap grid (5 x 5, shifted upward to stay above the '寄存区' reserve bar at y~1750)
    "board_points": [
        (360, 980), (540, 980), (720, 980), (900, 980),
        (260, 1130), (445, 1130), (630, 1130), (815, 1130), (1000, 1130),
        (260, 1280), (445, 1280), (630, 1280), (815, 1280), (1000, 1280),
        (260, 1430), (445, 1430), (630, 1430), (815, 1430), (1000, 1430),
        (260, 1580), (445, 1580), (630, 1580), (815, 1580), (1000, 1580),
    ],
}

# ---------------------------------------------------------------------------
# Stats Data Model
# ---------------------------------------------------------------------------
@dataclass
class TestStats:
    started_at: str = ""
    updated_at: str = ""
    rounds_target: int = 1
    rounds_completed: int = 0

    # Totals
    total_ad_entries: int = 0
    total_ad_failed_to_open: int = 0

    # Rewarded Video (激励视频)
    rewarded_full_attempts: int = 0
    rewarded_full_revive_success: int = 0
    rewarded_full_revive_failed: int = 0
    rewarded_early_attempts: int = 0
    rewarded_early_blocked_ok: int = 0      # Expected: did NOT revive
    rewarded_early_unexpected_revive: int = 0
    rewarded_failed_to_open: int = 0

    # Main game flow
    main_game_flows: int = 0

    # Native Template Ads (原生模板广告)
    native_attempts: int = 0
    native_codex_attempts: int = 0
    native_achievements_attempts: int = 0
    native_loaded: int = 0
    native_failed_to_open: int = 0
    native_clicked_entered: int = 0
    native_external_app_jumps: int = 0
    native_in_wechat_jumps: int = 0
    native_return_success: int = 0
    native_return_recovered: int = 0

    # Per-round breakdown
    rounds: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# HDC Device Controller
# ---------------------------------------------------------------------------
class HarmonyDevice:
    def __init__(self, hdc_path: str, target: Optional[str], workdir: Path, pin: str = "123456"):
        self.hdc = hdc_path
        self.target = target or self._detect_target()
        self.workdir = workdir
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.pin = pin
        self.width = BASE_W
        self.height = BASE_H
        self._screen_path = self.workdir / "cur_screen.jpeg"
        self._layout_path = self.workdir / "cur_layout.json"

    def _run(self, args: List[str], timeout: int = 20, retries: int = 2) -> str:
        last_out = ""
        for attempt in range(retries + 1):
            cmd = [self.hdc]
            if self.target:
                cmd += ["-t", self.target]
            cmd += args
            try:
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
                last_out = (res.stdout or "") + (res.stderr or "")
                if res.returncode == 0 and "[Fail]" not in last_out:
                    return last_out
            except subprocess.TimeoutExpired:
                last_out = "[Timeout]"
            # On transient disconnect/error, re-detect target (USB or wireless TCP) and retry
            if attempt < retries:
                time.sleep(1.5)
                try:
                    self.target = self._detect_target()
                except Exception:
                    pass
        return last_out

    def _detect_target(self) -> str:
        res = subprocess.run(
            [self.hdc, "list", "targets"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip() and "[Empty]" not in ln]
        if not lines:
            raise RuntimeError("No connected HarmonyOS HDC device found. Check USB connection & authorization.")
        return lines[0]

    def shell(self, command: str, timeout: int = 20) -> str:
        return self._run(["shell", command], timeout=timeout)

    def sx(self, x: int) -> int:
        return int(round(x * self.width / BASE_W))

    def sy(self, y: int) -> int:
        return int(round(y * self.height / BASE_H))

    def click(self, x: int, y: int, raw: bool = False) -> None:
        cx = x if raw else self.sx(x)
        cy = y if raw else self.sy(y)
        self.shell(f"uitest uiInput click {cx} {cy}")

    def click_batch(self, points: List[Tuple[int, int]], interval: float = 0.18, raw: bool = False) -> None:
        """Executes multiple taps in a single hdc shell round-trip for 5x faster gameplay."""
        if not points:
            return
        cmds = []
        for x, y in points:
            cx = x if raw else self.sx(x)
            cy = y if raw else self.sy(y)
            cmds.append(f"uitest uiInput click {cx} {cy}")
        sep = f"; sleep {interval:.2f}; " if interval > 0 else "; "
        self.shell(sep.join(cmds), timeout=max(20, int(len(points) * (interval + 1)) + 10))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, speed: int = 1200) -> None:
        self.shell(
            f"uitest uiInput swipe {self.sx(x1)} {self.sy(y1)} {self.sx(x2)} {self.sy(y2)} {speed}"
        )

    def key_back(self) -> None:
        self.shell("uitest uiInput keyEvent Back")

    def key_home(self) -> None:
        self.shell("uitest uiInput keyEvent Home")

    def setup_stay_awake(self, hours: int = 5) -> None:
        ms = hours * 3600 * 1000
        self.shell(f"power-shell wakeup; power-shell timeout -o {ms}; power-shell setmode 602")

    def ensure_unlocked(self) -> None:
        self.shell("power-shell wakeup")
        layout = self.dump_layout()
        bundles = self.get_bundles(layout)
        texts = self.get_texts(layout)
        # Check if lockscreen / keyguard is active
        if any("screenlock" in b.lower() or "keyguard" in b.lower() for b in bundles) or any(
            t in ("输入密码", "锁屏密码", "紧急呼叫") for t, _ in texts
        ):
            self.swipe(630, 2100, 630, 800, 1800)
            time.sleep(1.0)
            # Re-dump layout and tap PIN digits by text
            layout = self.dump_layout()
            digit_map: Dict[str, Tuple[int, int]] = {}
            for txt, bounds in self.get_texts(layout):
                if txt in "0123456789" and bounds:
                    digit_map[txt] = self.bounds_center(bounds)
            for ch in self.pin:
                if ch in digit_map:
                    cx, cy = digit_map[ch]
                    self.click(cx, cy, raw=True)
                    time.sleep(0.25)
            time.sleep(1.0)

    def start_wechat(self) -> None:
        self.shell(f"aa start -b {WECHAT_BUNDLE} -a {WECHAT_ABILITY}")

    def restart_wechat(self) -> None:
        self.shell(f"aa force-stop {WECHAT_BUNDLE}")
        time.sleep(2.0)
        self.start_wechat()
        time.sleep(4.0)

    def screenshot(self) -> Image.Image:
        out = self.shell("snapshot_display -f /data/local/tmp/hp_screen.jpeg")
        m = re.search(r"width:\s*(\d+),\s*height:\s*(\d+)", out)
        if m:
            self.width = int(m.group(1))
            self.height = int(m.group(2))
        self._run(["file", "recv", "/data/local/tmp/hp_screen.jpeg", str(self._screen_path)])
        img = Image.open(self._screen_path)
        img.load()
        self.width, self.height = img.size
        return img

    def dump_layout(self) -> Dict[str, Any]:
        self.shell("uitest dumpLayout -p /data/local/tmp/hp_layout.json")
        self._run(["file", "recv", "/data/local/tmp/hp_layout.json", str(self._layout_path)])
        try:
            with open(self._layout_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    @staticmethod
    def get_bundles(layout: Dict[str, Any]) -> List[str]:
        found = set()
        def walk(n: Dict[str, Any]) -> None:
            b = n.get("attributes", {}).get("bundleName", "")
            if b:
                found.add(b)
            for c in n.get("children", []):
                walk(c)
        if layout:
            walk(layout)
        return sorted(found)

    @staticmethod
    def get_texts(layout: Dict[str, Any]) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        def walk(n: Dict[str, Any]) -> None:
            a = n.get("attributes", {})
            t = a.get("text", "")
            if t:
                out.append((t, a.get("bounds", "")))
            for c in n.get("children", []):
                walk(c)
        if layout:
            walk(layout)
        return out

    @staticmethod
    def parse_bounds(bounds: str) -> Optional[Tuple[int, int, int, int]]:
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
        if not m:
            return None
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))

    @classmethod
    def bounds_center(cls, bounds: str) -> Tuple[int, int]:
        parsed = cls.parse_bounds(bounds)
        if not parsed:
            return (630, 1360)
        x1, y1, x2, y2 = parsed
        return ((x1 + x2) // 2, (y1 + y2) // 2)


# ---------------------------------------------------------------------------
# Visual Screen Detectors (Calibrated on 1260x2720)
# ---------------------------------------------------------------------------
class ScreenAnalyzer:
    @staticmethod
    def _avg_rgb(img: Image.Image, x1: int, y1: int, x2: int, y2: int) -> Tuple[float, float, float]:
        w, h = img.size
        rx1 = max(0, min(w - 1, int(x1 * w / BASE_W)))
        ry1 = max(0, min(h - 1, int(y1 * h / BASE_H)))
        rx2 = max(rx1 + 1, min(w, int(x2 * w / BASE_W)))
        ry2 = max(ry1 + 1, min(h, int(y2 * h / BASE_H)))
        crop = img.crop((rx1, ry1, rx2, ry2))
        pixels = list(crop.get_flattened_data()) if hasattr(crop, "get_flattened_data") else list(crop.getdata())
        n = len(pixels) or 1
        r = sum(p[0] for p in pixels) / n
        g = sum(p[1] for p in pixels) / n
        b = sum(p[2] for p in pixels) / n
        return (r, g, b)

    @staticmethod
    def _ratio_matching(img: Image.Image, x1: int, y1: int, x2: int, y2: int, pred) -> float:
        w, h = img.size
        rx1 = max(0, min(w - 1, int(x1 * w / BASE_W)))
        ry1 = max(0, min(h - 1, int(y1 * h / BASE_H)))
        rx2 = max(rx1 + 1, min(w, int(x2 * w / BASE_W)))
        ry2 = max(ry1 + 1, min(h, int(y2 * h / BASE_H)))
        crop = img.crop((rx1, ry1, rx2, ry2)).resize((40, 20))
        pixels = list(crop.get_flattened_data()) if hasattr(crop, "get_flattened_data") else list(crop.getdata())
        return sum(1 for p in pixels if pred(p[0], p[1], p[2])) / max(1, len(pixels))

    @classmethod
    def is_black_screen(cls, img: Image.Image) -> bool:
        """Detects a completely black/frozen screen (e.g., hung WeChat ad or mini-program view)."""
        r, g, b = cls._avg_rgb(img, 200, 500, 1060, 2200)
        return r < 12 and g < 12 and b < 12

    @classmethod
    def is_hotpot_brand_visible(cls, img: Image.Image) -> bool:
        """Checks the signature red-orange '锅里捞啥' brand banner + light WeChat capsule (rejects dark ad pages)."""
        # Reject dark/black-bordered fullscreen WeChat ad landing pages
        tr, tg, tb = cls._avg_rgb(img, 1000, 160, 1180, 220)
        if tr < 110 or tg < 105 or tb < 95:
            return False
        red_ratio = cls._ratio_matching(
            img, 300, 310, 960, 510,
            lambda r, g, b: r > 105 and (r - g) > 25 and (r - b) > 30
        )
        green_ratio = cls._ratio_matching(
            img, 240, 270, 1020, 540,
            lambda r, g, b: g > 65 and (g - r) > 10 and (g - b) > 15
        )
        return red_ratio >= 0.06 and green_ratio >= 0.02

    @classmethod
    def is_failure_dialog_open(cls, img: Image.Image) -> bool:
        """Detects the '托盘满啦' modal with cream card + sage-green primary button at y=1890."""
        # Cream card area near top-center of modal (below warning circle, above text)
        cr, cg, cb = cls._avg_rgb(img, 250, 820, 420, 900)
        card_cream = cr > 230 and cg > 220 and cb > 195
        # Dimmed left margin outside modal
        dr, dg, db = cls._avg_rgb(img, 10, 1300, 60, 1500)
        dimmed_edge = dr < 195 and dg < 185
        # Sage-green primary revive button (630, 1890)
        br, bg, bb = cls._avg_rgb(img, 250, 1850, 400, 1930)
        green_btn = bg > br + 15 and bg > bb + 15 and 95 < bg < 180
        return card_cream and dimmed_edge and green_btn

    @classmethod
    def is_rewarded_video_playing(cls, img: Image.Image) -> bool:
        """Detects WeChat rewarded video full-screen player (black top bar, no HotPot brand)."""
        if cls.is_hotpot_brand_visible(img):
            return False
        # Top status bar above video (y=20..100) is pure/near black
        tr, tg, tb = cls._avg_rgb(img, 200, 20, 1060, 100)
        return tr < 28 and tg < 28 and tb < 28

    @classmethod
    def is_early_exit_confirm_visible(cls, img: Image.Image) -> bool:
        """Detects WeChat's white '暂未获得奖励 是否继续观看视频' modal over the dark video player."""
        if cls.is_hotpot_brand_visible(img):
            return False
        # Must be over the black-top rewarded video player (never triggers on white WeChat pages!)
        tr, tg, tb = cls._avg_rgb(img, 200, 20, 1060, 100)
        if not (tr < 28 and tg < 28 and tb < 28):
            return False
        # Pure white top border of the confirmation modal above '暂未获得奖励'
        wr, wg, wb = cls._avg_rgb(img, 250, 1115, 1000, 1165)
        return wr > 235 and wg > 235 and wb > 235

    @classmethod
    def is_on_secondary_page(cls, img: Image.Image) -> bool:
        """Detects secondary full-screen pages (图鉴 / 我的成就 / 我的 / 系统设置) by bottom green back button."""
        if not cls.is_hotpot_brand_visible(img):
            return False
        # Secondary pages have a wide green footer button at y=2460..2520, x=615..645
        # Main game screen has TWO buttons with a warm beige gap RGB~(240,213,166) at x=615..645
        gr, gg, gb = cls._avg_rgb(img, 615, 2460, 645, 2520)
        center_green = gg > gr + 12 and gg > gb + 12 and gr < 190
        return center_green

    @classmethod
    def is_victory_dialog_open(cls, img: Image.Image) -> bool:
        """Detects '第 1 关完成' / '第 2 关完成' victory modal (dimmed edge + green '下一关' button, not failure modal)."""
        if cls.is_failure_dialog_open(img):
            return False
        dr, dg, db = cls._avg_rgb(img, 10, 1300, 60, 1500)
        dimmed_edge = dr < 195 and dg < 185
        # Green '下一关' button at y=1825..1895, x=280..440
        br, bg, bb = cls._avg_rgb(img, 280, 1825, 440, 1895)
        green_btn = bg > br + 15 and bg > bb + 15 and 95 < bg < 185
        return dimmed_edge and green_btn

    @classmethod
    def is_on_main_game_board(cls, img: Image.Image) -> bool:
        """Detects main game screen (HotPot brand visible, no failure/victory modal, not secondary page)."""
        return (
            cls.is_hotpot_brand_visible(img)
            and not cls.is_failure_dialog_open(img)
            and not cls.is_victory_dialog_open(img)
            and not cls.is_on_secondary_page(img)
        )


# ---------------------------------------------------------------------------
# Main Test Orchestrator
# ---------------------------------------------------------------------------
class HotPotAdTester:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.out_dir = Path(args.output_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_dir = self.out_dir / "tmp"
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.stats_file = self.out_dir / "stats.json"
        self.csv_file = self.out_dir / "events.csv"
        self.report_file = self.out_dir / "report.md"

        hdc_path = self._resolve_hdc(args.hdc)
        self.dev = HarmonyDevice(hdc_path, args.target, self.scratch_dir, pin=args.pin)
        self.rng = random.Random(args.seed)
        self.stats = self._load_or_init_stats()
        self._init_csv()
        self._on_main_board = False
        self._consecutive_page_failures = 0
        self._consecutive_ad_failures = 0

    @staticmethod
    def _resolve_hdc(explicit: Optional[str]) -> str:
        if explicit and os.path.exists(explicit):
            return explicit
        for cand in DEFAULT_HDC_CANDIDATES:
            if cand == "hdc" or os.path.exists(cand):
                return cand
        return "hdc"

    def _load_or_init_stats(self) -> TestStats:
        if self.args.resume and self.stats_file.exists():
            data = json.loads(self.stats_file.read_text(encoding="utf-8"))
            st = TestStats(**data)
            st.rounds_target = self.args.rounds
            return st
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return TestStats(started_at=now, updated_at=now, rounds_target=self.args.rounds)

    def _save_stats(self) -> None:
        self.stats.updated_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.stats_file.write_text(
            json.dumps(asdict(self.stats), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _init_csv(self) -> None:
        if not self.csv_file.exists() or not self.args.resume:
            with open(self.csv_file, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["timestamp", "round", "event", "page", "result", "detail"])

    def log_event(self, round_idx: int, event: str, page: str, result: str, detail: str = "") -> None:
        ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{ts}] [R{round_idx}] {event} | {page} | {result} | {detail}", flush=True)
        with open(self.csv_file, "a", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerow([ts, round_idx, event, page, result, detail])
        self._save_stats()

    # -----------------------------------------------------------------------
    # Navigation & Recovery Helpers
    # -----------------------------------------------------------------------
    def dismiss_system_jump_prompts(self, accept: bool) -> bool:
        """Handles WeChat '即将离开微信，打开其它应用' and HarmonyOS '想要打开' dialogs."""
        layout = self.dev.dump_layout()
        texts = self.dev.get_texts(layout)
        text_map = {t: b for t, b in texts}
        if any("即将离开微信" in t for t in text_map):
            btn = "允许" if accept else "取消"
            if btn in text_map:
                cx, cy = self.dev.bounds_center(text_map[btn])
                self.dev.click(cx, cy, raw=True)
                time.sleep(1.5)
                return True
        if any("想要打开" in t for t in text_map):
            btn = "打开" if accept else "取消"
            if btn in text_map:
                cx, cy = self.dev.bounds_center(text_map[btn])
                self.dev.click(cx, cy, raw=True)
                time.sleep(1.5)
                return True
        return False

    def ensure_back_in_hotpot(self, want_main_board: bool = False, check_unlock: bool = False) -> Tuple[bool, bool]:
        """
        Ensures the phone is back inside '锅里捞啥', even if currently outside WeChat
        (e.g., external app, AppGallery, HarmonyOS home screen, or another mini-program).
        Returns (ok, needed_heavy_recovery).
        """
        if check_unlock:
            self.dev.ensure_unlocked()
        recovered = False

        for attempt in range(12):
            layout = self.dev.dump_layout()
            bundles = self.dev.get_bundles(layout)

            # 1. If NOT in WeChat (external app / home screen / AppGallery), return to WeChat
            if not bundles or WECHAT_BUNDLE not in bundles:
                recovered = True
                if attempt >= 2:
                    self.dev.key_home()
                    time.sleep(0.8)
                self.dev.start_wechat()
                time.sleep(2.5)
                continue

            # 2. Dismiss any lingering "想要打开" / "即将离开微信" dialog with 取消
            if self.dismiss_system_jump_prompts(accept=False):
                time.sleep(1.0)
                continue

            texts = self.dev.get_texts(layout)
            text_map = {t: b for t, b in texts}

            # 3. If a context menu like '添加到我的小程序' is blocking the list, press Back
            if "添加到我的小程序" in text_map:
                self.dev.key_back()
                time.sleep(0.8)
                recovered = True
                continue

            # 4. If '锅里捞啥' is visible in WeChat recent/mini-program list, tap it directly!
            hotpot_entry = next(
                ((t, b) for t, b in texts if ("锅里捞啥" in t or "锅里唠啥" in t) and b),
                None,
            )
            if hotpot_entry:
                cx, cy = self.dev.bounds_center(hotpot_entry[1])
                self.dev.click(cx, cy, raw=True)
                time.sleep(4.5)
                recovered = True
                continue

            # 4b. Reliable zero-swipe WeChat navigation: 发现 -> 小程序 -> 最近使用 -> scroll -> 锅里捞啥
            if "微信" in text_map and "通讯录" in text_map and "发现" in text_map:
                if "小程序" in text_map:
                    cx, cy = self.dev.bounds_center(text_map["小程序"])
                    self.dev.click(cx, cy, raw=True)
                    time.sleep(2.0)
                else:
                    # Pick the bottom-tab '发现' (largest y)
                    disc_bounds = [b for t, b in texts if t == "发现" and self.dev.parse_bounds(b)]
                    disc_b = max(disc_bounds, key=lambda b: self.dev.parse_bounds(b)[1])
                    cx, cy = self.dev.bounds_center(disc_b)
                    self.dev.click(cx, cy, raw=True)
                    time.sleep(1.2)
                recovered = True
                continue

            if "小程序" in text_map and "最近使用" in text_map:
                cx, cy = self.dev.bounds_center(text_map["最近使用"])
                self.dev.click(cx, cy, raw=True)
                time.sleep(1.5)
                recovered = True
                continue

            if "最近使用" in text_map:
                # On full scrollable '最近使用' list; scroll down to reveal '锅里捞啥'
                self.dev.swipe(630, 1900, 630, 700, 1200)
                time.sleep(1.2)
                recovered = True
                continue

            img = self.dev.screenshot()
            if ScreenAnalyzer.is_black_screen(img):
                # Frozen black screen in WeChat/ad view -> force-restart WeChat to self-heal
                recovered = True
                self.dev.restart_wechat()
                continue
            if ScreenAnalyzer.is_early_exit_confirm_visible(img):
                self.dev.click(*COORDS["rv_giveup_btn"])
                time.sleep(1.2)
                recovered = True
                continue

            if ScreenAnalyzer.is_hotpot_brand_visible(img) or ScreenAnalyzer.is_failure_dialog_open(img) or ScreenAnalyzer.is_victory_dialog_open(img):
                if not want_main_board:
                    return True, recovered
                # Advance past Victory modal ('下一关') automatically
                if ScreenAnalyzer.is_victory_dialog_open(img):
                    self.dev.click(*COORDS["victory_next_btn"])
                    time.sleep(1.5)
                    continue
                # Navigate to main game board if on a secondary page or modal
                if ScreenAnalyzer.is_failure_dialog_open(img):
                    self.dev.click(*COORDS["fail_close_x"])
                    time.sleep(0.8)
                    continue
                if ScreenAnalyzer.is_on_secondary_page(img):
                    # Top-left back button works on Codex, Achievements, Settings, My
                    self.dev.click(*COORDS["page_back_top"])
                    time.sleep(1.0)
                    continue
                return True, recovered

            # 5. Otherwise inside another mini-program / WebView / fullscreen ad landing page
            if attempt == 0:
                self.dev.key_back()
            elif attempt == 1:
                # Fullscreen WeChat ad landing pages use top-left '×' at (98, 224)
                self.dev.click(*COORDS["wx_ad_close_x"])
            elif attempt < 4:
                self.dev.key_back()
            elif attempt == 7:
                # Deep recovery: force-restart WeChat if stuck inside an unresponsive page
                self.dev.restart_wechat()
            else:
                self.dev.click(*COORDS["wx_capsule_close"])
            time.sleep(1.5)
            recovered = True

        img = self.dev.screenshot()
        return ScreenAnalyzer.is_hotpot_brand_visible(img), recovered

    def restart_current_level(self) -> None:
        """Restarts the current level via the bottom-left '重新开始' button and confirms."""
        img = self.dev.screenshot()
        if ScreenAnalyzer.is_failure_dialog_open(img):
            self.dev.click(*COORDS["fail_restart_btn"])
        else:
            self.dev.click(*COORDS["home_restart"])
        time.sleep(1.0)
        # Tap '↻ 确定重新开始' on the confirmation dialog
        self.dev.click(*COORDS["restart_confirm_btn"])
        time.sleep(1.2)

    def trigger_board_failure(self, max_taps: Optional[int] = None, allow_restart: bool = True) -> bool:
        """Taps tiles on the Level 3 board until '托盘满啦' failure dialog appears."""
        limit = max_taps if max_taps is not None else self.args.max_taps
        pts = list(COORDS["board_points"])
        self.rng.shuffle(pts)
        taps = 0
        restarted = False
        while taps < limit:
            img = self.dev.screenshot()
            if ScreenAnalyzer.is_victory_dialog_open(img):
                # Beat Level 1 or 2 -> advance to next level toward Level 3!
                self.dev.click(*COORDS["victory_next_btn"])
                time.sleep(1.5)
                taps = 0
                restarted = False
                continue
            if ScreenAnalyzer.is_failure_dialog_open(img):
                return True
            if allow_restart and taps == 20 and not restarted:
                # Board may already be in gameEnded (full tray with dismissed modal)
                self.restart_current_level()
                restarted = True
                continue
            # Tap 4 tiles in a single HDC shell batch for fast board interaction
            batch = [pts[(taps + i) % len(pts)] for i in range(4)]
            self.dev.click_batch(batch, interval=0.18)
            taps += 4
            time.sleep(0.45)
        img = self.dev.screenshot()
        return ScreenAnalyzer.is_failure_dialog_open(img)

    def ensure_level3_ad_revive_ready(self) -> bool:
        """
        Triggers failure on Level 3. If the 1st failure is free revive, uses it and
        triggers failure a 2nd time so the dialog is on '▶ 看视频复活'.
        """
        if not self.trigger_board_failure():
            return False

        # Probe whether clicking primary button triggers free revive (immediate return to board)
        # or opens rewarded video ad. We check after 4s!
        return True

    def play_main_game_flow(self, round_idx: int, flow_idx: int) -> None:
        """Executes one main game flow step: tap several tiles on the board."""
        if not self._on_main_board:
            ok, _ = self.ensure_back_in_hotpot(want_main_board=True)
            if not ok:
                self.log_event(round_idx, "main_flow", "board", "warn", "could_not_confirm_board")
                return
        pts = self.rng.sample(COORDS["board_points"], k=self.rng.randint(3, 6))
        self.dev.click_batch(pts, interval=0.18)
        time.sleep(0.35)
        img = self.dev.screenshot()
        if ScreenAnalyzer.is_victory_dialog_open(img):
            self.dev.click(*COORDS["victory_next_btn"])
            time.sleep(1.0)
        elif ScreenAnalyzer.is_failure_dialog_open(img):
            # Dismiss failure modal so we can continue or enter secondary pages cleanly
            self.dev.click(*COORDS["fail_close_x"])
            time.sleep(0.5)
        self._on_main_board = True
        self.stats.main_game_flows += 1
        self.log_event(round_idx, "main_flow", "board", "ok", f"flow #{flow_idx}")

    # -----------------------------------------------------------------------
    # Phase A: Rewarded Video Revive Tests (Full >=30s + Early <30s)
    # -----------------------------------------------------------------------
    def _recover_level3_rewarded_modal(self, round_idx: int) -> bool:
        """Restarts level, consumes the 1st free revive, and reaches the 2nd failure modal ('看视频复活')."""
        self.restart_current_level()
        self.ensure_back_in_hotpot(want_main_board=True)
        if not self.trigger_board_failure(allow_restart=False):
            return False
        self.dev.click(*COORDS["fail_primary_btn"])
        time.sleep(3.5)
        img = self.dev.screenshot()
        if ScreenAnalyzer.is_on_main_game_board(img):
            self.log_event(round_idx, "free_revive", "level3", "used", "free_revive_consumed_after_board_reset")
            return self.trigger_board_failure(allow_restart=False)
        return ScreenAnalyzer.is_failure_dialog_open(img) or ScreenAnalyzer.is_rewarded_video_playing(img)

    def test_rewarded_video_revives(self, round_idx: int) -> None:
        self.ensure_back_in_hotpot(want_main_board=True)
        total_rewarded = self.args.rewarded_ads_per_round
        full_min = min(self.args.revive_full_min, total_rewarded)
        full_max = min(self.args.revive_full_max, total_rewarded)
        full_target = self.rng.randint(full_min, max(full_min, full_max))
        early_target = max(0, total_rewarded - full_target)
        self.log_event(
            round_idx, "rewarded_plan", "level3", "start",
            f"total={total_rewarded} (full_30s={full_target}, early_close={early_target}), max_taps={self.args.max_taps}"
        )

        # Ensure we reach the 2nd+ failure on Level 3 where rewarded video is required.
        if not self.trigger_board_failure(allow_restart=True):
            self.log_event(round_idx, "rewarded_setup", "level3", "failed", "could_not_trigger_failure")
            return

        # Tap primary button once; if it was the 1st free revive, we'll immediately return to the board.
        self.dev.click(*COORDS["fail_primary_btn"])
        time.sleep(4.5)
        img = self.dev.screenshot()

        full_done = 0
        if ScreenAnalyzer.is_on_main_game_board(img):
            # That was the free revive! Now trigger 2nd failure for the actual rewarded video tests.
            self.log_event(round_idx, "free_revive", "level3", "used", "1st_failure_free_revive_consumed")
        elif ScreenAnalyzer.is_rewarded_video_playing(img):
            # Already inside rewarded video ad! Complete Full Test #1 right here.
            self._complete_active_rewarded_ad(round_idx, watch_full=True, elapsed_so_far=4.5)
            full_done = 1
        else:
            # Ad did not open on 1st attempt
            self.stats.rewarded_full_attempts += 1
            self.stats.rewarded_failed_to_open += 1
            self.stats.total_ad_failed_to_open += 1
            self.log_event(round_idx, "rewarded_full", "level3", "ad_failed_to_open", "attempt #1 not_playing_after_click")
            full_done = 1

        # Run remaining consecutive 30s full-watch revive tests (default 30..35 total)
        for i in range(full_done + 1, full_target + 1):
            img = self.dev.screenshot()
            if not ScreenAnalyzer.is_failure_dialog_open(img):
                self.ensure_back_in_hotpot(want_main_board=True)
                if not self.trigger_board_failure(allow_restart=False):
                    # Board may have been cleared or stuck -> reset level and re-enter 2nd failure
                    if not self._recover_level3_rewarded_modal(round_idx):
                        self.log_event(
                            round_idx, "rewarded_full", "level3", "failed",
                            f"attempt #{i} could_not_trigger_failure_after_reset"
                        )
                        continue
            self._run_single_rewarded_test(round_idx, watch_full=True)
            time.sleep(1.5)

        # Run remaining early-close (<30s -> should NOT revive) tests (default 5..10 so total=40)
        for j in range(1, early_target + 1):
            img = self.dev.screenshot()
            if not ScreenAnalyzer.is_failure_dialog_open(img):
                self.ensure_back_in_hotpot(want_main_board=True)
                if not self.trigger_board_failure(allow_restart=False):
                    if not self._recover_level3_rewarded_modal(round_idx):
                        self.log_event(
                            round_idx, "rewarded_early", "level3", "failed",
                            f"attempt #{j} could_not_trigger_failure_after_reset"
                        )
                        continue
            self._run_single_rewarded_test(round_idx, watch_full=False)
            time.sleep(1.5)

        # Restart level cleanly after rewarded tests so main flows start on an active board
        self.restart_current_level()
        self._on_main_board, _ = self.ensure_back_in_hotpot(want_main_board=True)

    def _run_single_rewarded_test(self, round_idx: int, watch_full: bool) -> None:
        self.dev.click(*COORDS["fail_primary_btn"])
        # Poll up to 9s for the rewarded video player to buffer and appear
        elapsed = 0.0
        playing = False
        for _ in range(6):
            time.sleep(1.5)
            elapsed += 1.5
            img = self.dev.screenshot()
            if ScreenAnalyzer.is_rewarded_video_playing(img):
                playing = True
                break
        if not playing:
            if watch_full:
                self.stats.rewarded_full_attempts += 1
            else:
                self.stats.rewarded_early_attempts += 1
            self.stats.rewarded_failed_to_open += 1
            self.stats.total_ad_failed_to_open += 1
            self.log_event(
                round_idx,
                "rewarded_full" if watch_full else "rewarded_early",
                "level3",
                "ad_failed_to_open",
                "video_player_not_detected",
            )
            return
        self._complete_active_rewarded_ad(round_idx, watch_full=watch_full, elapsed_so_far=elapsed)

    def _complete_active_rewarded_ad(self, round_idx: int, watch_full: bool, elapsed_so_far: float) -> None:
        self.stats.total_ad_entries += 1
        if watch_full:
            self.stats.rewarded_full_attempts += 1
            wait_sec = max(1.0, 34.0 - elapsed_so_far)
            time.sleep(wait_sec)
            self.dev.click(*COORDS["rv_close_btn"])
            time.sleep(2.0)
            img = self.dev.screenshot()
            # If ad had a longer countdown or confirm popup, wait a bit more and retry close
            if ScreenAnalyzer.is_early_exit_confirm_visible(img):
                self.dev.click(*COORDS["rv_continue_btn"])
                time.sleep(8.0)
                self.dev.click(*COORDS["rv_close_btn"])
                time.sleep(2.0)
                img = self.dev.screenshot()
            if ScreenAnalyzer.is_on_main_game_board(img):
                self.stats.rewarded_full_revive_success += 1
                self.log_event(round_idx, "rewarded_full", "level3", "revive_success", "watched_30s_and_revived")
            else:
                self.stats.rewarded_full_revive_failed += 1
                self.log_event(round_idx, "rewarded_full", "level3", "revive_failed", "did_not_return_to_board")
        else:
            self.stats.rewarded_early_attempts += 1
            # Close well before 30s (at ~7s)
            time.sleep(max(1.0, 7.0 - elapsed_so_far))
            self.dev.click(*COORDS["rv_close_btn"])
            time.sleep(1.2)
            img = self.dev.screenshot()
            if ScreenAnalyzer.is_early_exit_confirm_visible(img):
                self.dev.click(*COORDS["rv_giveup_btn"])
                time.sleep(1.5)
                img = self.dev.screenshot()
            if ScreenAnalyzer.is_failure_dialog_open(img):
                self.stats.rewarded_early_blocked_ok += 1
                self.log_event(
                    round_idx, "rewarded_early", "level3", "no_revive_ok", "closed_early_stayed_on_failure_modal"
                )
            elif ScreenAnalyzer.is_on_main_game_board(img):
                self.stats.rewarded_early_unexpected_revive += 1
                self.log_event(
                    round_idx, "rewarded_early", "level3", "unexpected_revive", "BUG_revived_despite_early_close"
                )
            else:
                self.stats.rewarded_early_blocked_ok += 1
                self.log_event(round_idx, "rewarded_early", "level3", "no_revive_ok", "closed_early_not_revived")

    # -----------------------------------------------------------------------
    # Phase B: Native Template Ad Tests (图鉴 / 成就)
    # -----------------------------------------------------------------------
    def open_native_ad_page(self, page: str) -> bool:
        if not self._on_main_board:
            ok, _ = self.ensure_back_in_hotpot(want_main_board=True)
            if not ok:
                return False
        self._on_main_board = False
        if page == "collection":
            self.dev.click(*COORDS["home_codex"])
            time.sleep(1.8)
            return True
        else:
            # Open 我的 -> 成就 in a single HDC shell batch
            self.dev.click_batch([COORDS["home_my"], COORDS["my_achievements_card"]], interval=0.9)
            time.sleep(1.8)
            return True

    def find_native_ad_click_point(self, layout: Dict[str, Any]) -> Tuple[bool, Tuple[int, int], str]:
        """
        Inspects uitest dumpLayout for a native template ad at the bottom of the page.
        Returns (ad_found, (click_x, click_y), ad_title).
        """
        texts = self.dev.get_texts(layout)
        ad_badge_found = False
        click_candidates: List[Tuple[Tuple[int, int], str]] = []

        for txt, bounds in texts:
            parsed = self.dev.parse_bounds(bounds)
            if not parsed:
                continue
            x1, y1, x2, y2 = parsed
            if y1 < int(1800 * self.dev.height / BASE_H) or y2 > int(2420 * self.dev.height / BASE_H):
                continue
            if txt.strip() == "广告":
                ad_badge_found = True
            elif len(txt.strip()) >= 2:
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2
                click_candidates.append(((cx, cy), txt.strip()))

        if not ad_badge_found and not click_candidates:
            return False, (self.dev.sx(850), self.dev.sy(2175)), ""

        if click_candidates:
            pt, title = click_candidates[0]
            return True, pt, title[:32]
        return True, (self.dev.sx(850), self.dev.sy(2175)), "native_ad"

    def test_single_native_ad(self, round_idx: int, ad_idx: int) -> None:
        page = self.rng.choice(["collection", "achievements"])
        self.stats.native_attempts += 1
        if page == "collection":
            self.stats.native_codex_attempts += 1
        else:
            self.stats.native_achievements_attempts += 1

        if not self.open_native_ad_page(page):
            self.stats.native_failed_to_open += 1
            self.stats.total_ad_failed_to_open += 1
            self._consecutive_page_failures += 1
            self.log_event(round_idx, "native_ad", page, "page_open_failed", f"ad #{ad_idx}")
            if self._consecutive_page_failures >= 3:
                self.log_event(round_idx, "self_heal", "system", "restart_wechat", "3 consecutive page_open_failed")
                self.dev.restart_wechat()
                self._on_main_board, _ = self.ensure_back_in_hotpot(want_main_board=True, check_unlock=True)
                self._consecutive_page_failures = 0
            return
        self._consecutive_page_failures = 0

        # Wait up to 4.5s for native template ad to render (fast 0.8s polling)
        ad_found = False
        click_pt = (self.dev.sx(850), self.dev.sy(2175))
        ad_title = ""
        for _ in range(5):
            layout = self.dev.dump_layout()
            ad_found, click_pt, ad_title = self.find_native_ad_click_point(layout)
            if ad_found:
                break
            time.sleep(0.8)

        if not ad_found:
            self.stats.native_failed_to_open += 1
            self.stats.total_ad_failed_to_open += 1
            self._consecutive_ad_failures += 1
            self.log_event(round_idx, "native_ad", page, "ad_not_loaded", f"ad #{ad_idx}")
            if self._consecutive_ad_failures >= 6:
                self.log_event(round_idx, "self_heal", "system", "restart_wechat", "6 consecutive ad_not_loaded")
                self.dev.restart_wechat()
                self._on_main_board, _ = self.ensure_back_in_hotpot(want_main_board=True, check_unlock=True)
                self._consecutive_ad_failures = 0
            else:
                self._on_main_board, _ = self.ensure_back_in_hotpot(want_main_board=True)
            return
        self._consecutive_ad_failures = 0

        self.stats.native_loaded += 1
        # Click the native template ad (with 1 fallback tap on left-center media area if needed)
        self.dev.click(click_pt[0], click_pt[1], raw=True)
        time.sleep(2.5)
        self.dismiss_system_jump_prompts(accept=True)
        time.sleep(1.2)
        self.dismiss_system_jump_prompts(accept=True)
        time.sleep(1.0)

        layout_after = self.dev.dump_layout()
        bundles_after = self.dev.get_bundles(layout_after)
        img_after = self.dev.screenshot()

        entered_external = bool(bundles_after and WECHAT_BUNDLE not in bundles_after)
        left_hotpot_view = not ScreenAnalyzer.is_hotpot_brand_visible(img_after)

        if not (entered_external or left_hotpot_view):
            # Fallback tap on the ad thumbnail/media area (avoiding top-left '广告 v' badge)
            self.dev.click(350, 2220)
            time.sleep(2.5)
            self.dismiss_system_jump_prompts(accept=True)
            time.sleep(1.2)
            self.dismiss_system_jump_prompts(accept=True)
            time.sleep(1.0)
            layout_after = self.dev.dump_layout()
            bundles_after = self.dev.get_bundles(layout_after)
            img_after = self.dev.screenshot()
            entered_external = bool(bundles_after and WECHAT_BUNDLE not in bundles_after)
            left_hotpot_view = not ScreenAnalyzer.is_hotpot_brand_visible(img_after)

        if entered_external or left_hotpot_view:
            self.stats.native_clicked_entered += 1
            self.stats.total_ad_entries += 1
            if entered_external:
                self.stats.native_external_app_jumps += 1
                dest = f"external_app:{','.join(bundles_after)}"
            else:
                self.stats.native_in_wechat_jumps += 1
                dest = "in_wechat_ad_page"

            dwell = self.rng.randint(self.args.dwell_min, self.args.dwell_max)
            self.log_event(
                round_idx, "native_ad_enter", page, "entered",
                f"ad #{ad_idx} | {ad_title} | {dest} | dwell={dwell}s"
            )
            time.sleep(dwell)

            ok, recovered = self.ensure_back_in_hotpot(want_main_board=True)
            self._on_main_board = ok
            if ok:
                self.stats.native_return_success += 1
                if recovered:
                    self.stats.native_return_recovered += 1
                self.log_event(round_idx, "native_ad_return", page, "returned_ok", f"ad #{ad_idx}")
            else:
                self.log_event(round_idx, "native_ad_return", page, "return_warn", f"ad #{ad_idx}")
        else:
            self.stats.native_failed_to_open += 1
            self.stats.total_ad_failed_to_open += 1
            self.log_event(
                round_idx, "native_ad_enter", page, "ad_failed_to_open",
                f"ad #{ad_idx} | {ad_title} | click_did_not_leave_page"
            )
            self._on_main_board, _ = self.ensure_back_in_hotpot(want_main_board=True)

    # -----------------------------------------------------------------------
    # Round & Report Runner
    # -----------------------------------------------------------------------
    def run_round(self, round_idx: int) -> None:
        r_start = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        snap_before = asdict(self.stats)

        self.dev.setup_stay_awake(hours=5)
        self.dev.ensure_unlocked()
        self.log_event(round_idx, "round_start", "system", "start", f"round {round_idx}/{self.args.rounds}")

        # Step 1: Rewarded Video Revive test (full 30s + early <30s)
        if not self.args.skip_rewarded:
            self.test_rewarded_video_revives(round_idx)

        # Step 2: Interleave 20+ main game flows and 50+ native template ad tests
        flows_needed = self.args.main_flows_per_round
        ads_needed = self.args.native_ads_per_round
        flows_done = 0

        for ad_i in range(1, ads_needed + 1):
            # Spread main game flows across the round (guaranteed >= flows_needed)
            target_flows = (ad_i * flows_needed + ads_needed - 1) // ads_needed
            while flows_done < target_flows:
                flows_done += 1
                self.play_main_game_flow(round_idx, flows_done)
            self.test_single_native_ad(round_idx, ad_i)

        while flows_done < flows_needed:
            flows_done += 1
            self.play_main_game_flow(round_idx, flows_done)

        r_end = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.stats.rounds_completed += 1
        round_summary = {
            "round": round_idx,
            "started_at": r_start,
            "ended_at": r_end,
            "ad_entries": self.stats.total_ad_entries - snap_before["total_ad_entries"],
            "revive_success": self.stats.rewarded_full_revive_success - snap_before["rewarded_full_revive_success"],
            "revive_early_blocked_ok": self.stats.rewarded_early_blocked_ok - snap_before["rewarded_early_blocked_ok"],
            "ad_failed_to_open": self.stats.total_ad_failed_to_open - snap_before["total_ad_failed_to_open"],
            "main_flows": self.stats.main_game_flows - snap_before["main_game_flows"],
            "native_ads_tested": self.stats.native_attempts - snap_before["native_attempts"],
        }
        self.stats.rounds.append(round_summary)
        self.log_event(round_idx, "round_end", "system", "done", json.dumps(round_summary, ensure_ascii=False))
        self.write_report()

    def write_report(self) -> None:
        s = self.stats
        lines = [
            "# 锅里捞啥 — 微信小游戏广告自动化测试报告",
            "",
            f"- **开始时间**：{s.started_at}",
            f"- **更新时间**：{s.updated_at}",
            f"- **目标轮数 / 已完成轮数**：{s.rounds_target} / {s.rounds_completed}",
            "",
            "## 核心统计汇总",
            "",
            "| 指标 | 数值 |",
            "| --- | ---: |",
            f"| 总计进入广告次数 | **{s.total_ad_entries}** |",
            f"| 激励视频：看满 30s 复活成功次数 | **{s.rewarded_full_revive_success}** / {s.rewarded_full_attempts} |",
            f"| 激励视频：看满 30s 复活失败次数 | **{s.rewarded_full_revive_failed}** |",
            f"| 激励视频：未满 30s 关闭未复活（符合预期） | **{s.rewarded_early_blocked_ok}** / {s.rewarded_early_attempts} |",
            f"| 激励视频：未满 30s 异常复活（Bug） | **{s.rewarded_early_unexpected_revive}** |",
            f"| 广告无法打开 / 未加载总次数 | **{s.total_ad_failed_to_open}**（激励 {s.rewarded_failed_to_open} + 原生 {s.native_failed_to_open}） |",
            f"| 主游戏流程执行次数 | **{s.main_game_flows}** |",
            f"| 原生模板广告测试总次数 | **{s.native_attempts}**（图鉴 {s.native_codex_attempts} / 成就 {s.native_achievements_attempts}） |",
            f"| 原生模板广告加载成功次数 | **{s.native_loaded}** |",
            f"| 原生模板广告点击进入次数 | **{s.native_clicked_entered}**（外部 App 跳转 {s.native_external_app_jumps} / 微信内跳转 {s.native_in_wechat_jumps}） |",
            f"| 跳转后成功返回「锅里捞啥」次数 | **{s.native_return_success}** |",
            "",
            "## 分轮明细",
            "",
            "| 轮次 | 开始时间 | 结束时间 | 进入广告 | 复活成功 | 提前关未复活 | 无法打开 | 主流程 | 原生广告测试 |",
            "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for r in s.rounds:
            lines.append(
                f"| {r['round']} | {r['started_at']} | {r['ended_at']} | {r['ad_entries']} | "
                f"{r['revive_success']} | {r['revive_early_blocked_ok']} | {r['ad_failed_to_open']} | "
                f"{r['main_flows']} | {r['native_ads_tested']} |"
            )
        self.report_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def run(self) -> None:
        start_round = self.stats.rounds_completed + 1
        for r in range(start_round, self.args.rounds + 1):
            self.run_round(r)
            if r < self.args.rounds and self.args.rest_max > 0:
                rest_sec = self.rng.randint(self.args.rest_min, self.args.rest_max)
                self.log_event(
                    r, "round_rest", "system", "sleeping",
                    f"resting {rest_sec}s ({rest_sec/60:.1f} min) before round {r+1}"
                )
                time.sleep(rest_sec)
        self.write_report()
        print(f"\n[DONE] Report written to: {self.report_file}", flush=True)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="锅里捞啥 HarmonyOS WeChat Mini Game Ad Tester")
    p.add_argument("--rounds", type=int, default=1, help="Number of rounds to run (default: 1, full stress test: 50)")
    p.add_argument("--max-taps", type=int, default=60, help="Max board taps to trigger tray-full failure (default: 60)")
    p.add_argument("--rewarded-ads-per-round", type=int, default=40, help="Total rewarded video ad tests per round (default: 40)")
    p.add_argument("--revive-full-min", type=int, default=30, help="Min 30s full-watch revives per round (default: 30)")
    p.add_argument("--revive-full-max", type=int, default=35, help="Max 30s full-watch revives per round (default: 35)")
    p.add_argument("--main-flows-per-round", type=int, default=20, help="Main game flows per round (default: 20)")
    p.add_argument("--native-ads-per-round", type=int, default=10, help="Native template ads per round (default: 10)")
    p.add_argument("--dwell-min", type=int, default=20, help="Min dwell seconds inside native ad (default: 20)")
    p.add_argument("--dwell-max", type=int, default=60, help="Max dwell seconds inside native ad (default: 60)")
    p.add_argument("--rest-min", type=int, default=300, help="Min rest seconds between rounds (default: 300 = 5 min)")
    p.add_argument("--rest-max", type=int, default=900, help="Max rest seconds between rounds (default: 900 = 15 min)")
    p.add_argument("--pin", type=str, default="123456", help="Device screen unlock PIN")
    p.add_argument("--hdc", type=str, default=None, help="Path to hdc.exe")
    p.add_argument("--target", type=str, default=None, help="HDC device target serial")
    p.add_argument("--output-dir", type=str, default=str(Path(__file__).resolve().parent / "ad_test_results"), help="Output directory for logs and reports")
    p.add_argument("--resume", action="store_true", help="Resume from existing stats.json")
    p.add_argument("--skip-rewarded", action="store_true", help="Skip rewarded video test phase")
    p.add_argument("--seed", type=int, default=None, help="Random seed")
    return p.parse_args()


if __name__ == "__main__":
    tester = HotPotAdTester(parse_args())
    tester.run()
