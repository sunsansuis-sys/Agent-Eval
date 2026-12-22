"""Fetch once by hash, then calibrate SWE-bench Verified cases without any model."""
import argparse
import io
import json
from pathlib import Path
import tarfile
import urllib.request
import zipfile

from agent_eval.harness.swe import RUNNER, apply_patch, outcomes, run_box, sha
from . import db
from .experiments.coding_cases import preflight

LOCK=json.loads(Path(__file__).with_name("experiments").joinpath("swe-lock.json").read_bytes())
ROOT=db.DATA/"swe-v1"


def checked(path,digest):
    data=path.read_bytes()
    if sha(data)!=digest:
        raise ValueError("Checksum mismatch: "+path.name)
    return data


def get(cache,file,digest,url,fetch):
    path=cache/file
    if not path.exists() and fetch:
        path.parent.mkdir(exist_ok=True,parents=True)
        with urllib.request.urlopen(url,timeout=120) as res:
            data=res.read(80000000)
        if sha(data)!=digest:
            raise ValueError("Download checksum mismatch: "+file)
        path.write_bytes(data)
    return checked(path,digest)


def pack(files):
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for name,content in sorted(files.items()):
            info=zipfile.ZipInfo(name)
            info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,content,compresslevel=3)
    return out.getvalue()


def safe(name):
    return all(x not in ("",".","..") for x in name.split("/")) and "\\" not in name and ":" not in name


def dependencies(cache,fetch):
    files={}
    for filename,digest in LOCK["wheels"].items():
        path=cache/"wheels"/filename
        url=None
        if fetch and not path.exists():
            pkg,v=filename.split("-")[:2]
            with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/{v}/json",timeout=30) as res:
                url=next(f["url"] for f in json.load(res)["urls"] if f["filename"]==filename)
        wheel=get(cache,"wheels/"+filename,digest,url,fetch)
        with zipfile.ZipFile(io.BytesIO(wheel)) as z:
            for name in z.namelist():
                if safe(name) and not name.endswith((".so",".pyd")):
                    files[name]=z.read(name)
    return pack(files)


def project(item,cache,fetch):
    data=get(cache,item["id"]+".tar.gz",item["archive"],
             "https://codeload.github.com/"+item["repo"]+"/tar.gz/"+item["base"],fetch)
    prefix={"django/django":"django/","sympy/sympy":"sympy/","pallets/flask":"src/flask/"}[item["repo"]]
    files={}
    with tarfile.open(fileobj=io.BytesIO(data),mode="r:gz") as t:
        for entry in t:
            if not entry.isfile():
                continue
            name=entry.name.split("/",1)[1]
            if not safe(name):
                raise ValueError("Unsafe path in repository")
            if name.startswith((prefix,"tests/","LICENSE")) or name in ("README.rst","README.md"):
                files[name]=t.extractfile(entry).read()
    return prefix,files


def prepare(cache,fetch,items):
    import duckdb
    ROOT.mkdir(exist_ok=True,parents=True)
    get(cache,"test.parquet",LOCK["parquet"],
        "https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified/resolve/"+
        LOCK["revision"]+"/data/test-00000-of-00001.parquet?download=true",fetch)
    rows={r[0]:json.loads(r[1]) for r in duckdb.execute(
        "select instance_id, to_json(t) from read_parquet(?) t",[str(cache/"test.parquet")]).fetchall()}
    deps=dependencies(cache,fetch)
    (ROOT/"deps.zip").write_bytes(deps)
    for item in items:
        n=item["id"]
        r=rows[n]
        if r["repo"]!=item["repo"] or r["base_commit"]!=item["base"]:
            raise ValueError("Issue metadata mismatch")
        prefix,files=project(item,cache,fetch)
        paths={line.split()[2][2:] for diff in (r["patch"],r["test_patch"])
               for line in diff.splitlines() if line.startswith("diff --git ")}
        src={name:files[name].decode() for name in paths}
        tests=apply_patch(src,r["test_patch"])
        reference=apply_patch(src,r["patch"])
        if set(tests)&set(reference) or any(not path.startswith(prefix) for path in reference):
            raise ValueError("Invalid patch scope")
        fail,keep=[json.loads(r[k]) for k in ("FAIL_TO_PASS","PASS_TO_PASS")]
        if (not fail or not keep or len(set(fail+keep))!=len(fail+keep) or
                [len(fail),len(keep)]!=[item["fail"],item["keep"]]):
            raise ValueError("Invalid test split")
        path=next(p for p in tests if "/test_" in p or p.endswith("/tests.py"))
        cfg=dict(repo=r["repo"],module=path[6:-3].replace("/","."))
        if prefix=="sympy/":
            cfg["targets"]=[path+"::"+test for test in keep]
            full=[path+"::"+test for test in fail+keep]
        elif prefix=="src/flask/":
            cfg["targets"]=keep
            full=fail+keep
        else:
            full=[]
        directory=ROOT/n
        directory.mkdir(exist_ok=True)
        code=pack(files)
        public=dict(item=item,issue=r["problem_statement"],prefix=prefix,config=cfg,public_names=keep,
                    project=sha(code),deps=sha(deps))
        hidden=dict(item=n,fail=fail,keep=keep,overrides=tests,targets=full)
        for key,value in (("repository",public),("tests",hidden),("reference",reference)):
            (directory/(key+".json")).write_bytes(json.dumps(value,ensure_ascii=False,sort_keys=True).encode())
        (directory/"project.zip").write_bytes(code)
        print("prepared",n,len(code),flush=True)


def calibrate(item,image,debug=False):
    n=item["id"]
    path=ROOT/n
    public=json.loads((path/"repository.json").read_bytes())
    tests=json.loads((path/"tests.json").read_bytes())
    gold=json.loads((path/"reference.json").read_bytes())
    project=checked(path/"project.zip",public["project"])
    deps=checked(ROOT/"deps.zip",public["deps"])
    if public["item"]!=item or tests["item"]!=n or tests["keep"]!=public["public_names"]:
        raise ValueError("Metadata differs from the frozen issue")
    row=dict(instance=n,base_commit=item["base"],issue=item["issue"],pr=item["pr"],runner=sha(RUNNER.encode()),
             repository=sha((path/"repository.json").read_bytes()),tests=sha((path/"tests.json").read_bytes()),
             reference=sha((path/"reference.json").read_bytes()),verified=True)
    for stage in ("base","gold","public"):
        overrides={} if stage=="public" else dict(tests["overrides"])
        config=dict(public["config"],debug=debug,calibrate=stage=="base")
        if stage!="public":
            config["targets"]=tests["targets"]
        if stage=="gold":
            overrides.update(gold)
        result=run_box(image,project,deps,overrides,config)
        f=outcomes(result,tests["fail"]) if stage!="public" else {}
        p=outcomes(result,tests["keep"])
        expected="failed" if stage=="base" else "passed"
        if stage=="base" and item.get("base_exception"):
            expected="error"
            if result.get("exceptions")!={name:item["base_exception"] for name in tests["fail"]}:
                raise ValueError("Unexpected exception, refusing to calibrate "+n)
            row["base_exception"]=item["base_exception"]
        good=(all(v==expected for v in f.values())
              and all(v=="passed" for v in p.values()) and result["rc"]==(1 if stage=="base" else 0))
        row[stage]=dict(rc=result["rc"],fail_to_pass=list(f.values()),pass_to_pass=list(p.values()))
        print(n,stage,good,result["rc"],len(f),len(p),flush=True)
        if not good:
            row["verified"]=False
            if debug:
                print("mismatch",f,list((k,v) for k,v in p.items() if v!="passed")[:2],
                      result["events"][:1],result.get("log","")[-640:],flush=True)
    (path/"calibration.json").write_text(json.dumps(dict(row,image=image)),encoding="utf8")
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache",type=Path,default=ROOT/"upstream")
    parser.add_argument("--fetch",action="store_true")
    parser.add_argument("--prepare",action="store_true")
    parser.add_argument("--verify",action="store_true")
    parser.add_argument("--debug",action="store_true")
    parser.add_argument("--ids",nargs="+")
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    items=[v for v in LOCK["items"] if not args.ids or v["id"] in args.ids]
    if not items or (args.ids and len(items)!=len(args.ids)):
        parser.error("Unknown or duplicate instance")
    if args.prepare or args.fetch:
        prepare(args.cache,args.fetch,items)
    if args.verify:
        image=preflight([])
        results=[calibrate(item,image,args.debug) for item in items]
        if args.out:
            args.out.write_text(json.dumps(dict(image=image,revision=LOCK["revision"],model_calls=0,
                                                results=results),indent=2)+"\n",encoding="utf8")
        if not all(r["verified"] for r in results):
            raise SystemExit(1)
    elif not args.prepare and not args.fetch:
        parser.error("select --fetch, --prepare or --verify")


if __name__=="__main__":
    main()

