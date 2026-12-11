"""状态机 + 双帧防抖。"""
IDLE, COOKING_UI, FERT_UI, COOKING_DETAIL = "IDLE", "COOKING_UI", "FERT_UI", "COOKING_DETAIL"


class StateMachine:
    def __init__(self, start=IDLE, debounce=2):
        self.state = start
        self.debounce = debounce
        self._candidate = None
        self._count = 0

    def update(self, desired):
        """返回 (当前状态, 是否刚发生切换)。"""
        if desired == self.state:
            self._candidate = None
            self._count = 0
            return self.state, False
        if desired != self._candidate:
            self._candidate = desired
            self._count = 1
            return self.state, False
        self._count += 1
        if self._count >= self.debounce:
            self.state = desired
            self._candidate = None
            self._count = 0
            return self.state, True
        return self.state, False
