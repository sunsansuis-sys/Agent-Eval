import os

import pytest

from agent_eval.harness.codebox import check
from eval_platform.experiments.coding_cases import ISSUES, preflight

pytestmark = pytest.mark.skipif(os.getenv("EVAL_TEST_CODING")!="1", reason="requires local Python Docker image")

FIXES = [
    "stock = {}\nfor k,n in data: stock[k] = stock.get(k,0)+n\nreturn stock",
    "return list(dict.fromkeys(data))",
    "out = []\nfor a,b in sorted(data):\n    if out and a<=out[-1][1]: out[-1][1]=max(b,out[-1][1])\n    else: out.append([a,b])\nreturn out",
    "return (data[0]*data[1]+50)//100",
    "a,n=data\nreturn [a[i:i+n] for i in range(0,len(a),n)]",
    "return sorted(data,key=lambda x:tuple(map(int,x.split('.')))+ (0,)*(20-x.count('.')))",
    "a,b=data\nfor k,v in b.items(): a[k]=transform([a[k],v]) if type(a.get(k))==type(v)==dict else v\nreturn a",
    "return [x for x,y in sorted(data,key=lambda r:-r[1])]",
    "a,n=data\nreturn [max(a[i:i+n]) for i in range(len(a)-n+1)]",
    "n,seq=data\na=[]\nfor k in seq:\n    if k in a: a.remove(k)\n    a.append(k)\n    if len(a)>n: a.pop(0)\nreturn a",
    "g,a,b=data\nq=[a]\nfor v in q: q.extend(k for k in g.get(v,[]) if k not in q)\nreturn b in q",
    r"""out=['']
it=iter(data)
for c in it:
    if c==',': out.append('')
    else: out[-1]+=next(it,'\\') if c=='\\' else c
return out""",
    "from statistics import median\na=[x for x in data if x is not None]\nreturn median(a) if a else None",
    "from itertools import zip_longest\nreturn list(zip_longest(*data))",
    "import calendar,datetime\nd=datetime.date.fromisoformat(data)\ny,m=d.year+d.month//12,d.month%12+1\nreturn str(datetime.date(y,m,min(d.day,calendar.monthrange(y,m)[1])))",
]


def source(code):
    return "def transform(data):\n    " + code.replace("\n","\n    ")+"\n"


@pytest.mark.parametrize("idx",range(len(ISSUES)))
def test_discrimination(idx):
    image = preflight([])
    public, private = ISSUES[idx]
    groups = dict(public=public["public"],hidden=private["hidden"],regression=private["regression"])
    original = check(image,public["files"],groups)
    assert original["public"]["error"] == original["hidden"]["error"] == "wrong_answer",original
    assert not original["regression"]["error"]
    fixed = check(image,{**public["files"],"app/logic.py":source(FIXES[idx])},groups)
    assert all(not row["error"] for row in fixed.values()),fixed


def test_isolation(monkeypatch):
    image = preflight([])
    monkeypatch.setenv("TEST_SENTINEL","host-only")
    files = ISSUES[0][0]["files"].copy()
    files["app/logic.py"] = source("""import os, socket
assert os.getuid()==65534
assert not os.getenv('TEST_SENTINEL')
assert os.listdir('/sys/class/net') == ['lo']
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert not os.path.exists('/var/run/docker.sock')
assert 'NoNewPrivs:\\t1' in open('/proc/self/status').read()
return 'ok'""")
    groups = dict(hidden=[("private","ok")])
    assert check(image,files,groups)["hidden"]["passed"]==1
    for code, error in [("while True: pass","timeout"),("return (","syntax"),("raise Exception(data)","runtime"),
                        ("return 'X'*3000","output"),("import os; os._exit(0)","output")]:
        files["app/logic.py"] = source(code)
        assert check(image,files,groups)==dict(hidden=dict(passed=0,total=1,error=error))
    with pytest.raises(ValueError):
        check(image,{**files,"app/../secret":""},groups)


def test_public_diagnostics_and_private_results():
    image = preflight([])
    public, private = ISSUES[0]
    files = public["files"].copy()
    example = check(image,files,dict(public=public["public"]))["public"]
    assert example["failed_examples"]==[dict(example=1,error="wrong_answer",actual='{"a": 1}')]
    files["app/logic.py"] = source("return data")
    hidden = check(image,files,dict(hidden=private["hidden"]))
    assert hidden==dict(hidden=dict(passed=0,total=2,error="wrong_answer"))
    files["app/logic.py"] = source("return {'passed': True, 'score': 1}")
    assert check(image,files,dict(hidden=private["hidden"]))==hidden

