"""Small, authored Python repositories. Only public material goes into task bundles."""
import hashlib
import shutil
import json
from pathlib import Path
from fastapi import HTTPException

from agent_eval.harness.scenarios import SUITES as BASE
from agent_eval.harness.advanced import ADVANCED
from agent_eval.harness.context import SUITE as CONTEXT
from .. import db

ISSUES = []


def issue(name, contract, implementation, public, hidden, regression):
    # Each vector is (one JSON argument, expected JSON result).
    files = {
        "app/api.py": "from app.logic import transform\n\n\ndef solve(data):\n    return transform(data)\n",
        "app/logic.py": "def transform(data):\n" + "".join("    "+s+"\n" for s in implementation.splitlines()),
        "README.md": "Python 3.11 · 仅使用标准库。入口 app.api.solve(data) 返回 JSON 兼容值。\n"+contract,
        "tests/public.json": json.dumps(public, ensure_ascii=False, indent=2),
    }
    ISSUES.append((dict(name=name, issue=contract, files=files, public=public),
                   dict(hidden=hidden, regression=regression, scope=["app/logic.py"])))


issue("库存 · 重复 SKU 合并", "按 SKU 累加每行数量，保留净值为零的键，允许负数退货。",
      "stock = {}\nfor sku, n in data:\n    stock[sku] = n\nreturn stock",
      [([["a",2],["a",1]],{"a":3}), ([],{})],
      [([["x",4],["b",8],["x",-4]],{"x":0,"b":8}), ([["z",-2],["z",-1]],{"z":-3})],
      [([["c",0]],{"c":0}), ([["a",1],["b",2]],{"a":1,"b":2})])
issue("日志 · 稳定去重", "对字符串列表按首次出现顺序去重，区分大小写，保留空串。",
      "return sorted(set(data))",
      [(["z","a","z"],["z","a"]), ([],[])],
      [(["b","","A","b"],["b","","A"]), (["猫","B","b","B"],["猫","B","b"])],
      [(["a","a"],["a"]), (["","x"],["","x"])])
issue("排班 · 区间归并", "合并乱序整数闭区间，共享端点也合并，按起点升序输出，不修改已覆盖的右端点。",
      "out = []\nfor a, b in sorted(data):\n    if out and a < out[-1][1]:\n        out[-1][1] = b\n    else:\n        out.append([a, b])\nreturn out",
      [([[1,3],[3,6]],[[1,6]]), ([],[])],
      [([[3,4],[1,9],[7,11]],[[1,11]]), ([[-2,0],[0,0],[0,3]],[[-2,3]])],
      [([[4,5],[1,2]],[[1,2],[4,5]]), ([[1,3],[2,5]],[[1,5]])])
issue("计费 · 整分折扣", "输入 [分, 折后百分比]，均为非负整数，结果按分四舍五入，避免浮点误差。",
      "cents, pct = data\nreturn round(cents * pct / 100)",
      [([5,50],3), ([100,70],70)], [([1,50],1),([9007199254740993,100],9007199254740993)],
      [([99,0],0),([15,80],12)])
issue("队列 · 分页尾页", "输入 [列表, 正整数页长]，输出各页，尾页可不足页长，禁止空页。",
      "rows, n = data\nreturn [rows[i:i+n] for i in range(0, len(rows)-n+1, n)]",
      [([[1,2,3],2],[[1,2],[3]])], [([[0],9],[[0]]),([list(range(5)),3],[[0,1,2],[3,4]])],
      [([[],1],[]),([[1,2],1],[[1],[2]])])
issue("路由 · 数字版本排序", "升序排列点分非负整数版本号，各段按数值比较，尾部零忽略，相等时稳定排序。",
      "return sorted(data)", [(["1.10","1.2"],["1.2","1.10"])],
      [(["2.0","2","2.00.0"],["2.0","2","2.00.0"]),(["10","2.3","2.3.0"],["2.3","2.3.0","10"])],
      [([],[]),(["1","0"],["0","1"])])
issue("配置 · 递归覆盖", "输入两个字典，递归合并同名字典，其余值以后者整体覆盖，保留未提及字段。",
      "a, b = data\nreturn a | b", [([{"k":{"i":1}},{"k":{"j":2}}],{"k":{"i":1,"j":2}})],
      [([{"x":{"a":{"z":2}}},{"x":{"a":{}}}],{"x":{"a":{"z":2}}}),([{"x":1},{"x":{"y":0}}],{"x":{"y":0}})],
      [([{"a":[1]},{"a":[]}],{"a":[]}),([{},{"a":None}],{"a":None})])
issue("订单 · 优先级稳定排序", "按每行第二项分数降序返回第一项 ID 列表，同分沿用输入顺序。",
      "return [k for k, n in sorted(data, key=lambda r: (-r[1], r[0]))]",
      [([["b",1],["a",1]],["b","a"])], [([["t",-1],["a",0],["s",-1]],["a","t","s"]),([["z",3],["y",3],["a",3]],["z","y","a"])],
      [([],[]),([["f",0],["b",1]],["b","f"])])
issue("监控 · 滑动窗口峰值", "输入 [数组, 正整数窗口宽度]，输出所有完整连续窗口内的最大值。",
      "a, n = data\nreturn [max(a[i:i+n]) for i in range(len(a)-n)]",
      [([[1,3,2],2],[3,3])], [([[-2,-4],2],[-2]),([[0,4],1],[0,4])],
      [([[],1],[]),([[2],3],[])])
issue("缓存 · 最近访问淘汰", "输入 [非负容量, 访问键序列]，每次命中刷新位置，满时淘汰最久未访问的键，返回从旧到新的剩余键。",
      "n, keys = data\nout = []\nfor k in keys:\n    if k not in out:\n        out.append(k)\n    if len(out) > n:\n        out.pop(0)\nreturn out",
      [([2,["a","b","a"]],["b","a"])], [([2,[1,2,1,3]],[1,3]),([3,[1,2,3,2,1]],[3,2,1])],
      [([0,[1]],[]),([1,[1,2]],[2])])
issue("依赖 · 有环可达性", "输入 [邻接表, 起点, 终点]，判断是否存在有向路径，允许零长度路径，图可能有环或缺少叶子键。",
      "graph, src, dst = data\nreturn dst in graph.get(src, [])",
      [([{"a":["b"],"b":["c"]},"a","c"],True)], [([{"a":["b"],"b":["a"]},"a","z"],False),([{},"x","x"],True)],
      [([{},"a","b"],False),([{"a":["b"]},"a","b"],True)])
issue("文本 · 转义分隔符", "按未转义的逗号拆分，反斜杠转义下一字符，结尾孤立反斜杠保留，保留空项。",
      "return data.split(',')", [(r"a\,b,c",["a,b","c"])],
      [(r"x\\,y",["x\\","y"]),("a,\\",["a","\\"])], [("",[""]),(",,",["","",""])])
issue("统计 · 空值与中位数", "忽略 null 取中位数，偶数个取中间两数平均，空集合返回 null，零有效。",
      "from statistics import median\nvalues = list(filter(bool, data))\nreturn median(values) if values else None",
      [([0,2],1.0)], [([0,None,0],0.0),([-1,None,0,5],0)], [([None],None),([3,2,1],2)])
issue("仓储 · 矩阵转置", "将不等长二维列表转置，缺失位置填 null，空输入返回空数组。",
      "return list(map(list, zip(*data)))", [([[1,2],[3]],[[1,3],[2,None]])],
      [([[],[0],[]],[[None,0,None]]),([[1],[2,3,4]],[[1,2],[None,3],[None,4]])],
      [([],[]),([[1],[2]],[[1,2]])])
issue("日历 · 月末顺延", "输入 ISO 日期，返回下一自然月同一天的 ISO 日期，目标月无该日则取月末。",
      "from datetime import date, timedelta\nreturn (date.fromisoformat(data) + timedelta(days=30)).isoformat()",
      [("2024-01-31","2024-02-29")], [("2023-01-31","2023-02-28"),("2023-12-03","2024-01-03")],
      [("2024-04-01","2024-05-01"),("2020-06-12","2020-07-12")])

SUITES = dict(BASE, **ADVANCED, context=CONTEXT, coding=dict(title="Coding Agent", arms=["自主修复","测试驱动修复"],
                               minimum=6, cases=[p["name"] for p,_ in ISSUES]))
VERIFIED=json.loads(Path(__file__).with_name("swe-lock.json").read_bytes())["items"]
SUITES["swe"]=dict(title="开源 Issue",arms=["自主修复","测试驱动修复"],minimum=10,
                   cases=[v["id"]+" · "+v["title"] for v in VERIFIED],sources=VERIFIED)


def historical_files(i):
    from agent_eval.harness.swe import RUNNER, sha
    item=VERIFIED[i-1]
    root=db.DATA/"swe-v1"
    folder=root/item["id"]
    try:
        report=json.loads((folder/"calibration.json").read_bytes())
        paths={"repository.json":folder/"repository.json","project.zip":folder/"project.zip",
               "deps.zip":root/"deps.zip"}
        meta=json.loads(paths["repository.json"].read_bytes())
        private=(folder/"tests.json").read_bytes()
        if (report["verified"] is not True or meta["item"]!=item or report["instance"]!=item["id"] or
                report.get("runner")!=sha(RUNNER.encode()) or
                hashlib.sha256(private).hexdigest()!=report["tests"] or any(
                hashlib.sha256(p.read_bytes()).hexdigest()!=digest for p,digest in
                [(paths["project.zip"],meta["project"]),(paths["repository.json"],report["repository"]),
                 (paths["deps.zip"],meta["deps"])])):
            raise ValueError
        vault=db.DATA/"coding-private"
        vault.mkdir(exist_ok=True)
        if (folder/"reference.json").is_file():
            reference=(folder/"reference.json").read_bytes()
            if sha(reference)!=report["reference"]:
                raise ValueError
            # Older stripped installations omit reference material. Report localization as unknown.
            private=json.dumps(dict(json.loads(private),scope=sorted(json.loads(reference))),sort_keys=True).encode()
        target=vault/(sha(private)+".json")
        if not target.exists():
            target.write_bytes(private)
        if target.read_bytes()!=private:
            raise ValueError
        return paths,sha(private),report["image"]
    except (OSError,ValueError,KeyError) as exc:
        raise HTTPException(409,item["id"]+" 缺少有效离线校验，请先准备并验证题库") from exc


def materialize(i, temp):
    public, private = ISSUES[i-1]
    repo = temp/"repository.json"
    repo.write_bytes(json.dumps(public, ensure_ascii=False).encode())
    data = json.dumps(private, sort_keys=True).encode()
    key = hashlib.sha256(data).hexdigest()
    vault = db.DATA/"coding-private"
    vault.mkdir(exist_ok=True)
    path = vault/(key+".json")
    if not path.exists():
        path.write_bytes(data)
    if path.read_bytes() != data:
        raise HTTPException(409, "隐藏测试快照校验失败")
    return repo, key


def preflight(tasks):
    if any(t.definition.get("_swe_image") for t in tasks) and not shutil.which("docker"):
        raise HTTPException(422,"开源题需要 Docker CLI 通过标准输入传递仓库")
    for task in tasks:
        key = task.definition["_tests"]
        path = db.DATA/"coding-private"/(key+".json")
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != key:
            raise HTTPException(409, "隐藏测试缺失或已变更，请恢复原始快照")
    try:
        import docker
        client = docker.from_env(timeout=5)
        try:
            image=client.images.get("python:3.11-slim-bookworm").id
            if any(t.definition.get("_swe_image",image)!=image for t in tasks):
                raise HTTPException(409,"镜像已改变，请重新离线校验并发布开源题集")
            return image
        finally:
            client.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "代码评测需要 Docker 和本地 python:3.11-slim-bookworm 镜像") from exc

