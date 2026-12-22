"""Public-record transformations. Never receives a task key, oracle or simulator."""
from base64 import b64decode
from functools import lru_cache
import gzip
import hashlib
from pathlib import Path
import re

KEYS = ("budget", "qty", "deadline", "blocked", "reference")
POLICIES = dict(full="完整历史", window="滑动窗口", micro="工具截断", summary="模型摘要",
                structured="结构化状态", retrieve="字段检索", hybrid="检索与窗口")


@lru_cache(maxsize=1)
def codec():
    # Use only the packaged ranks. get_encoding() could otherwise make a network call.
    import tiktoken
    data = gzip.decompress(Path(__file__).with_name("cl100k_base.tiktoken.gz").read_bytes())
    if hashlib.sha256(data).hexdigest() != "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7":
        raise ValueError("参考词表校验失败")
    ranks = {b64decode(b): int(r) for b, r in (line.split() for line in data.splitlines())}
    pattern = r"'(?i:[sdmt]|ll|ve|re)|[^\r\n\p{L}\p{N}]?+\p{L}++|\p{N}{1,3}+| ?[^\s\p{L}\p{N}]++[\r\n]*+|\s++$|\s*[\r\n]|\s+(?!\S)|\s"
    return tiktoken.Encoding("cl100k_base", pat_str=pattern, mergeable_ranks=ranks, special_tokens={})


def count(text):
    return len(codec().encode_ordinary(text))


def crop(text, budget, tail=False):
    if budget <= 0:
        return ""
    ids = codec().encode_ordinary(text)
    return codec().decode(ids[-budget:] if tail else ids[:budget], errors="ignore")


def field_rows(text, order):
    pattern = rf"^{re.escape(order)} v([0-9]+) ([a-z]+)=([A-Za-z0-9-]+)$"
    for match in re.finditer(pattern, text, re.MULTILINE):
        version, key, value = match.groups()
        if key in KEYS:
            yield int(version), key, value, match.group()


def latest(text, order):
    rows = {}
    for version, key, value, _ in field_rows(text, order):
        if key not in rows or version >= rows[key][0]:
            rows[key] = (version, value)
    return {k: value for k, (_, value) in rows.items()}


def render(order, values):
    return "\n".join(f"{order} v1 {key}={val}" for key, val in values.items() if key in KEYS)


class ContextManager:
    """The budget applies to the history segment, excluding current tools and instructions."""
    def __init__(self, policy, budget):
        if policy not in (*POLICIES, "adaptive") or budget < 128:
            raise ValueError("未知策略或历史预算过小")
        self.policy, self.budget = policy, budget

    def build(self, order, history, summary, stage="commit", verify=None):
        if self.policy == "adaptive":
            from .adaptive import pack
            text, self.allocation = pack(order, history, self.budget, stage, verify)
            return text
        policy, budget = self.policy, self.budget
        if policy == "full" or count(history) <= budget:
            return history
        if policy == "window":
            return crop(history, budget, tail=True)
        if policy == "micro":
            return crop(history, budget)
        if policy == "summary":
            return crop(render(order, summary), budget)
        if policy == "structured":
            return crop(render(order, latest(history, order)), budget)
        # Exact lexical retrieval on order and slot, newest first. Keep raw source versions.
        rows = sorted(field_rows(history, order), key=lambda r: -r[0])
        hits = "\n".join(r[3] for r in rows)
        if policy == "retrieve":
            return crop(hits, budget)
        head = crop(hits, budget // 2)
        return crop(head + "\n" + crop(history, budget-count(head)-2, tail=True), budget)

