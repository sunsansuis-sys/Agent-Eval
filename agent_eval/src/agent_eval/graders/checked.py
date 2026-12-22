"""Fail closed even when a task-specific grader catches a failed judge call."""
import math


class CheckedJudge:
    def __init__(self, judge):
        self.delegate = judge
        self.failure = None
        self.completed = 0

    def __getattr__(self, name):
        method = getattr(self.delegate, name)
        if name not in {"evaluate", "evaluate_actions", "evaluate_visual", "evaluate_classifications"}:
            return method

        def checked(*args, **kwargs):
            self.check()
            try:
                result = method(*args, **kwargs)
                if not math.isfinite(result.score) or not 0 <= result.score <= 1:
                    raise ValueError("无效裁判分值")
                self.completed += 1
                return result
            except Exception as exc:
                self.failure = exc
                raise
        return checked

    def check(self):
        if self.failure is not None:
            raise RuntimeError(f"裁判必评项失败，请使用原执行证据补评：{self.failure}") from self.failure

