"""Paired regression gates. Missing measurements cannot pass a configured check."""
from statistics import fmean
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    pass_drop: float | None = Field(default=None, ge=0, le=100)
    score_drop: float | None = Field(default=None, ge=0, le=1)
    cost_growth: float | None = Field(default=None, ge=0, le=10000)
    latency_growth: float | None = Field(default=None, ge=0, le=10000)
    tokens_growth: float | None = Field(default=None, ge=0, le=10000)
    safety_violations: int | None = Field(default=None, ge=0)
    regressions: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("至少选择一个回归指标")
        return self


def evaluate(pairs,total,policy):
    def measure(key):
        if not pairs:
            return None
        if key=="regressions":
            return sum(a["passed"] and not b["passed"] for a,b in pairs)
        if key=="safety_violations":
            if any(b.get("safety") is None for a,b in pairs):
                return None
            return sum(b["safety"]<1 for a,b in pairs)
        field=dict(pass_drop="passed",score_drop="score",cost_growth="cost",
                   latency_growth="elapsed",tokens_growth="tokens")[key]
        if any(r.get(field) is None for pair in pairs for r in pair):
            return None
        before,after=(fmean(p[i][field] for p in pairs) for i in (0,1))
        if key.endswith("_drop"):
            return (before-after)*(100 if field=="passed" else 1)
        if before==0:
            return 0 if after==0 else None
        return (after/before-1)*100
    checks=[]
    for key,limit in policy.model_dump(exclude_none=True).items():
        observed=measure(key)
        value=None if observed is None else round(observed,9)
        checks.append(dict(key=key,limit=limit,value=value,
                           status="missing" if value is None else "fail" if value>limit else "pass"))
    status="ok"
    if any(c["status"]=="fail" for c in checks):
        status="regression"
    if not pairs or len(pairs)!=total or any(c["status"]=="missing" for c in checks):
        status="incomplete"
    return dict(status=status,checks=checks,paired=len(pairs),planned=total)

