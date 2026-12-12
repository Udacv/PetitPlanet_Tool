"""配肥计时：单桶模型——关掉配肥界面即开始倒计时并替代旧记录，世界标签只做校准。"""
import time

from .vision.match import format_duration


class FermentManager:
    def __init__(self, store, notify=None, clock=None, lead_s=0):
        self.store = store
        self.notify = notify or (lambda text: None)
        self.clock = clock or time.time
        self.lead_s = lead_s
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
        """是否本帧读世界标签带：走近桶边或每 10s 机会性补扫，用于校准倒计时。"""
        if "重新配肥" in interact_raw:
            return True
        now = self.clock()
        if now - self._last_scan > 10:
            self._last_scan = now
            return True
        return False

    # ---------- FERT_UI 生命周期 ----------
    def on_fert_ui(self, duration_s):
        if duration_s:
            self.last_duration_s = duration_s

    def on_fert_ui_closed(self):
        """FERT_UI 消失 → 视为新一轮配肥已开始：立即生效，旧记录自动替代（单桶）。"""
        d = self.last_duration_s
        self.last_duration_s = None
        if not d:
            return None
        now = self.clock()
        fid = self.store.add_ferment(
            status="active", started_at=now, duration_s=d, ends_at=now + d,
            created_at=now, source="auto")
        self._supersede_others(fid)
        self.clock_suspect = False
        self.notify(f"已记录配肥，剩余 {format_duration(d)}")
        return fid, d

    def _supersede_others(self, fid):
        for j in self.store.get_ferments():
            if j["status"] == "active" and j["id"] != fid:
                self.store.update_ferment(j["id"], status="superseded")

    # ---------- 世界标签校准 ----------
    def calibrate(self, remaining_s, found_label):
        """active 记录看到世界标签 → 漂移校准（游戏下线后配肥仍倒计时，本地时钟可能偏）。"""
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
            if j["status"] != "active":
                continue
            if j["ends_at"] <= now:
                if not j["notified"]:
                    self.store.update_ferment(j["id"], notified=1)
                    self.notify("配肥完成！可以去收获肥料了")
                self.store.update_ferment(j["id"], status="done")
            elif not j["notified"] and j["ends_at"] - self.lead_s <= now:
                self.store.update_ferment(j["id"], notified=1)
                self.notify(f"配肥即将完成（约{format_duration(j['ends_at'] - now)}）")

    # ---------- 手动兜底 ----------
    def manual_add(self, duration_s, note="手动添加"):
        now = self.clock()
        fid = self.store.add_ferment(
            status="active", started_at=now, duration_s=duration_s,
            ends_at=now + duration_s, created_at=now, source="manual", note=note)
        self._supersede_others(fid)
        self.notify(f"已记录配肥，剩余 {format_duration(duration_s)}")
        return fid

    def cancel(self, fid):
        self.store.update_ferment(fid, status="cancelled")
