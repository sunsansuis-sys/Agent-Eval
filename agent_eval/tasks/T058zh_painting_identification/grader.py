"""Deterministic grader for T058zh_painting_identification."""

from agent_eval.graders.base import AbstractGrader
from agent_eval.graders.image_qa_oracle import ImageQAOracleMixin


class PaintingIdentificationGrader(ImageQAOracleMixin, AbstractGrader):
    """Oracle-based image QA grader for T38_painting_identification."""
