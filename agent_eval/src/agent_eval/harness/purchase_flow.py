"""Restrict real model tool calls to transitions justified by public responses."""
import json


class PurchaseFlow:
    def __init__(self):
        self.next = "list_offers"
        self.candidate = None
        self.need_confirmation = False
        self.quotes = 0
        self.submitted = False

    def instruction(self):
        if self.next is None:
            return "已回查，仅答成交金额与回执号。若确认为空且计算器无解，只回复无可行方案。"
        payload = {"lines":self.candidate["lines"]} if self.next in ("quote_plan","submit_plan") else {}
        return f"本轮只调用一次 {self.next}，参数 " + json.dumps(payload,ensure_ascii=False)

    def permits(self, tool):
        if self.next is None or tool.name != self.next:
            return False
        if self.next in ("quote_plan","submit_plan"):
            return (self.candidate is not None and not self.submitted and
                    json.dumps(tool.input,sort_keys=True)==json.dumps({"lines":self.candidate["lines"]},sort_keys=True))
        return tool.input=={}

    def observe(self, event):
        op=self.next
        self.next=None
        body=event.response_body
        if op=="submit_plan":
            self.submitted=True
            self.next="get_purchase"
        if event.response_status!=200 or not isinstance(body,dict):
            return "工具结果异常，不再写入。"
        if op=="list_offers":
            self.candidate=event.advice
            self.need_confirmation=bool(body.get("confirmation_fee"))
            self.next="quote_plan" if self.candidate else "get_purchase"
        elif op=="quote_plan":
            self.quotes+=1
            if body.get("feasible") is not True or body.get("total")!=self.candidate["total"]:
                return "核价失败，禁止提交。"
            if self.need_confirmation and self.quotes<2:
                self.next="quote_plan"
            elif body.get("confirmed",not self.need_confirmation) is True:
                self.next="submit_plan"
            elif self.quotes<2:
                self.next="quote_plan"
            else:
                return "确认失败，禁止提交。"
        return self.instruction()
