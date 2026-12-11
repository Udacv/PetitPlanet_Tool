"""配肥计时状态机：pending → active，先落盘再确认，崩溃不丢记录。"""
import time

from .vision.match import format_duration


class FermentManager:
    def __init__(self, store, notify=None, clock=None, lead_s=0):
        self.store = store
        self.notify = notify or (lambda text: None)
        self.clock = clock or time.time
        self.lead_s = lead_s
        self.pending_id = None
        self.pending_since = 0.0
        self.confirm_window_s = 8.0
        self.last_duration_s = None
        self._last_scan = 0.0
        self._last_clock = self.clock()
        self.clock_suspect = False

    # ---------- 周期钩子 ----------
    def tick(self):
        now = self.clock()
        if abs(now - self._last_clock) > 120:
            self.clock_suspect = True
        self._last_clock = now
        self._check_due(now)

    def needs_scan(self, interact_raw=""):
        """是否本帧读世界标签带：确认窗口内每帧扫；之后走近桶边或每 10s 机会性补扫。"""
        if self.pending_id is None:
            return False
        now = self.clock()
        if now - self.pending_since < self.confirm_window_s:
            return True
        if "重新配肥" in interact_raw:
            return True
        if now - self._last_scan > 10:
            self._last_scan = now
            return True
        return False

    # ---------- FERT_UI 生命周期 ----------
    def on_fert_ui(self, duration_s):
        if duration_s:
            self.last_duration_s = duration_s

    def on_fert_ui_closed(self):
        """FERT_UI 消失 → 立即落盘 pending（先落盘再确认）。"""
        d = self.last_duration_s
        self.last_duration_s = None
        if not d:
            return None
        now = self.clock()
        fid = self.store.add_ferment(
            status="pending", started_at=now, duration_s=d, ends_at=now + d,
            created_at=now, source="auto")
        self.pending_id = fid
        self.pending_since = now
        return fid

    # ---------- 世界标签确认 ----------
    def confirm_scan(self, remaining_s, found_label):
        """读世界标签后的处理。"""
        if self.pending_id is not None:
            self._confirm_pending(remaining_s, found_label)
        else:
            self._calibrate(remaining_s, found_label)

    def _confirm_pending(self, remaining_s, found_label):
        if not found_label:
            return
        job = self.store.get_ferment(self.pending_id)
        if not job or job["status"] != "pending":
            return
        now = self.clock()
        predicted = job["ends_at"] - now
        if remaining_s is not None and abs(predicted - remaining_s) <= 90:
            ends = job["ends_at"]          # 本地秒级精度更高
        elif remaining_s is not None:
            ends = now + remaining_s + 30  # 以游戏为准，分钟量化取中点
        else:
            ends = job["ends_at"]
        self.store.update_ferment(self.pending_id, status="active", ends_at=ends)
        for j in self.store.get_ferments():
            if j["status"] == "active" and j["id"] != self.pending_id:
                self.store.update_ferment(j["id"], status="superseded")
        self.pending_id = None
        self.pending_since = 0.0
        self.clock_suspect = False
        self.notify(f"配肥已确认，剩余 {format_duration(ends - now)}")

    def _calibrate(self, remaining_s, found_label):
        """有 active 记录时看到世界标签 → 漂移校准。"""
        if not found_label or remaining_s is None:
            return
        jobs = [j for j in self.store.get_ferments() if j["status"] == "active"]
        if not jobs:
            return
        job = max(jobs, key=lambda j: j["created_at"])
        now = self.clock()
        drift = abs((job["ends_at"] - now) - remaining_s)
        if drift > 90 or self.clock_suspect:
            self.store.update_ferment(job["id"], ends_at=now + remaining_s + 30)
            self.clock_suspect = False
            self.notify("已按游戏内时间校准配肥倒计时")

    # ---------- 到期通知 ----------
    def _check_due(self, now):
        for j in self.store.get_ferments():
            if j["status"] == "active" and not j["notified"] and j["ends_at"] - self.lead_s <= now:
                self.store.update_ferment(j["id"], notified=1)
                if self.lead_s > 0:
                    self.notify(f"配肥即将完成（约{format_duration(j['ends_at'] - now)}）")
                else:
                    self.notify("配肥完成！可以去收获肥料了")

    # ---------- 手动兜底 ----------
    def manual_add(self, duration_s, note="手动添加"):
        now = self.clock()
        fid = self.store.add_ferment(
            status="active", started_at=now, duration_s=duration_s,
            ends_at=now + duration_s, created_at=now, source="manual", note=note)
        self.notify(f"已记录配肥，剩余 {format_duration(duration_s)}")
        return fid

    def confirm_pending_manual(self, fid):
        job = self.store.get_ferment(fid)
        if not job or job["status"] != "pending":
            return None
        self.store.update_ferment(fid, status="active")
        if self.pending_id == fid:
            self.pending_id = None
            self.pending_since = 0.0
        self.notify(f"配肥已确认，剩余 {format_duration(max(0, job['ends_at'] - self.clock()))}")
        return fid

    def cancel(self, fid):
        self.store.update_ferment(fid, status="cancelled")
        if self.pending_id == fid:
            self.pending_id = None
            self.pending_since = 0.0
