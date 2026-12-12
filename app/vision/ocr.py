"""RapidOCR 封装 + 按 ROI 哈希缓存：界面静止时重复帧零识别开销。"""
import numpy as np


class Ocr:
    def __init__(self):
        self._engine = None
        self._cache = {}

    def _put(self, key, value):
        # 缓存上限：钓鱼高频帧若误入缓存会无限膨胀，超限逐出最旧条目
        if len(self._cache) >= 512:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = value

    def _get_engine(self):
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self._engine = RapidOCR(det_limit_side_len=320, det_limit_type="max")
        return self._engine

    def read(self, bgr: np.ndarray, cache_key=None):
        """返回 [(conf, text)]，按 (行, x) 排序。"""
        if cache_key is not None:
            hit = self._cache.get(cache_key)
            if hit is not None:
                return hit
        result, _ = self._get_engine()(bgr)
        lines = []
        if result:
            for box, text, score in result:
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                lines.append((min(xs), min(ys), float(score), str(text)))
        lines.sort(key=lambda t: (round(t[1] / 8), t[0]))
        out = [(c, t) for _, _, c, t in lines]
        if cache_key is not None:
            self._put(cache_key, out)
        return out

    def stats(self):
        return {"cache_entries": len(self._cache)}

    def read_rec(self, bgr: np.ndarray, cache_key=None):
        """整图单行识别（跳过检测器），返回 [(conf, text)]。
        适用于单个小数字徽章——检测器对该类小目标不稳定，识别器直读反而可靠。"""
        if cache_key is not None:
            hit = self._cache.get(cache_key)
            if hit is not None:
                return hit
        result, _ = self._get_engine()(bgr, use_det=False, use_cls=False)
        out = [(float(s), str(t)) for t, s in (result or [])]
        if cache_key is not None:
            self._put(cache_key, out)
        return out
