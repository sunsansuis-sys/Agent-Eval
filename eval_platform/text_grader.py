"""Trusted grader copied into a standalone text task's immutable bundle."""
from agent_eval.graders.base import AbstractGrader
from agent_eval.models.trace import DimensionScores


class TextGrader(AbstractGrader):
    def grade(self, messages, dispatches, task, audit_data=None, judge=None, **kwargs):
        if judge is None:
            raise RuntimeError("自定义文本题需要评分模型")
        answer = self._get_final_assistant_text(messages).strip()
        if not answer:
            return DimensionScores(completion=0, robustness=0)
        rubric = task.judge_rubric
        if task.reference_solution:
            rubric += "\n\n参考答案（仅供评分）\n" + task.reference_solution
        result = judge.evaluate(task_prompt=task.prompt.text, conversation=answer,
                                actions_summary="单轮文本作答，无外部工具。", rubric=rubric)
        return DimensionScores(completion=result.score, robustness=self.compute_robustness(dispatches))
