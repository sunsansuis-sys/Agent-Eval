"""Deterministic grader for T057_deepseek_logo_identification."""

from agent_eval.graders.base import AbstractGrader
from agent_eval.graders.image_qa_oracle import ImageQAOracleMixin


class DeepseekLogoIdentificationGrader(ImageQAOracleMixin, AbstractGrader):
    """Oracle-based image QA grader for T37_deepseek_logo_identification."""
