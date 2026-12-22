"""Deterministic grader for M101_chinese_food_identification_zh."""

from agent_eval.graders.base import AbstractGrader
from agent_eval.graders.image_qa_oracle import ImageQAOracleMixin


class ChineseFoodIdentificationGrader(ImageQAOracleMixin, AbstractGrader):
    """Oracle-based image QA grader for T29_chinese_food_identification."""
