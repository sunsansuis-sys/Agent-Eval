"""Deterministic grader for T056zh_phone_model_comparison."""

from agent_eval.graders.base import AbstractGrader
from agent_eval.graders.image_qa_oracle import ImageQAOracleMixin


class PhoneModelComparisonGrader(ImageQAOracleMixin, AbstractGrader):
    """Oracle-based image QA grader for T39_phone_model_comparison."""
