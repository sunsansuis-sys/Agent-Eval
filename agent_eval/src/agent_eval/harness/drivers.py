"""Scheduling for replayable local environments. No grader or answers in a driver."""
import os
from typing import Protocol, Callable


class Environment(Protocol):
    turn: int
    done: bool

    def observe(self) -> tuple[str, dict]: ...
    def step(self, action: dict) -> tuple[int, dict]: ...
    def facts(self) -> dict: ...


def native(active, request, dispatch, limit):
    while active():
        dispatch(*request())


def graph(active, request, dispatch, limit):
    # No remote callbacks for a local experiment.
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    from langgraph.graph import END, START, StateGraph

    if not active():
        return

    def model_node(state):
        role, reply = request()
        return {"role": role, "reply": reply}

    def tool_node(state):
        dispatch(state["role"], state["reply"])
        return {}

    flow = StateGraph(dict)
    flow.add_node("decision", model_node)
    flow.add_node("environment", tool_node)
    flow.add_edge(START, "decision")
    flow.add_edge("decision", "environment")
    flow.add_conditional_edges("environment", lambda state: "decision" if active() else END)
    flow.compile().invoke({}, config={"recursion_limit": 2 * limit + 4})


class PlanAct:
    """Insert a separately budgeted planner decision before an irreversible write.

    Both actors see the same public view. The planner has no execution rights.
    The only message forwarded to the executor is the proposed plan.
    """
    def __init__(self, environment):
        self.env = environment
        self.plan = None
        self.plans = 0

    def __getattr__(self, key):
        return getattr(self.env, key)

    def checkpoint(self):
        return dict(self.env.checkpoint(), plan=self.plan, plans=self.plans)

    def observe(self, **kwargs):
        role, view = self.env.observe(**kwargs)
        if role != "commit":
            return role, view
        if self.plan is None:
            task = "依照约束和报价提出采购计划"
            if "domain" in view:
                from .context_domains import DOMAINS, rule
                task = rule(DOMAINS[view["domain"]]) + " 请提出执行计划"
            return "planner", dict(view, stage="plan", instruction=(
                '仅做规划，不提交。' + task + '，输出 {"plan":"简短的约束、候选和核验步骤"}。'))
        return role, dict(view, plan=self.plan)

    def step(self, action):
        if self.env.stage == "commit" and self.plan is None:
            self.env.record_view("planner", self.observe()[1])
            self.plans += 1
            self.env.tool_name = "planner.propose"
            plan = action.get("plan")
            if set(action) != {"plan"} or not isinstance(plan, str) or not 0 < len(plan.strip()) <= 600:
                self.env.invalid += 1
                return 422, dict(error="规划格式错误")
            self.plan = plan
            return 200, dict(sent=True)
        return self.env.step(action, public_view=self.observe()[1])

    def facts(self):
        return dict(self.env.facts(), planning_calls=self.plans)


DRIVERS: dict[str, Callable] = {"native": native, "langgraph": graph, "planact": native}
LABELS = {"native": "Native", "langgraph": "LangGraph", "planact": "Plan → Act"}


def supported(kind):
    return list(DRIVERS) if kind == "context" else ["native", "langgraph"]

