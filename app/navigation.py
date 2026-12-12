"""三期导航：录制路径回放（开环）+ 帧差卡住检测（闭环兜底）。

- RoutePlayer：按 route.json 的 (按键, 时长) 时间线循环持键，近似重走
  用户录制的海岸一圈。开环漂移由卡住检测与水缘安全网兜底。
- StuckDetector：WALKING 时对背景带做相邻帧 absdiff 均值；按住方向键但
  画面长期静止 = 卡住（撞墙/贴边），供控制器触发 RECOVER 恢复链。
"""

WALK_KEYS = ("w", "a", "s", "d")


class RoutePlayer:
    def __init__(self, route):
        self.steps = [(str(s["hold"]).lower(), float(s["dur"]))
                      for s in (route or {}).get("steps", [])
                      if str(s.get("hold", "")).lower() in WALK_KEYS
                      and float(s.get("dur", 0)) > 0]
        self.loop = bool((route or {}).get("loop", True))
        self._t0 = None

    @property
    def total_s(self):
        return sum(d for _, d in self.steps)

    def reset(self, now):
        self._t0 = now

    def current(self, now):
        """当前应持有的方向键（小写 w/a/s/d）或 None（路线结束/为空）。"""
        if not self.steps:
            return None
        if self._t0 is None:
            self._t0 = now
        t = now - self._t0
        total = self.total_s
        if t >= total and not self.loop:
            return None
        t %= total
        acc = 0.0
        for key, dur in self.steps:
            acc += dur
            if t < acc:
                return key
        return None


class StuckDetector:
    def __init__(self, rect=None, thresh=1.5, seconds=3.0):
        self.rect = rect
        self.thresh = thresh
        self.seconds = seconds
        self._prev = None
        self._stuck_since = None

    def reset(self):
        self._prev = None
        self._stuck_since = None

    def update(self, frame, now) -> bool:
        """返回 True = 持续卡住超过 seconds。frame 为 BGRA 帧。"""
        if frame is None:
            return False
        if self._prev is not None:
            a = self._prev[..., :3].astype("int16")
            b = frame[..., :3].astype("int16")
            d = abs(a - b).mean(axis=2)
            if self.rect is not None:
                d = d[self.rect[1]:self.rect[3], self.rect[0]:self.rect[2]]
            diff = float(d.mean())
        else:
            diff = None
        self._prev = frame
        if diff is not None and diff < self.thresh:
            if self._stuck_since is None:
                self._stuck_since = now
            return now - self._stuck_since >= self.seconds
        self._stuck_since = None
        return False
