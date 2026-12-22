"""Seeded procurement cases and single-experiment holdouts. No provider calls."""
import copy
import json
import random
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import yaml
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from agent_eval.graders.sourcing import exhaustive
from agent_eval.harness.allocation import propose
from agent_eval.models.task import TaskDefinition
from .. import db
from ..catalog import PROJECT, snapshot_engine, snapshot_files, verify_bundle
from .plan import digest

VERSION = 'procurement-gen-v1'
SOURCE = PROJECT / 'tasks/P401'


class Recipe(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    seed: int = Field(ge=0, le=2147483647)
    development: int = Field(default=6, ge=1, le=30)
    holdout: int = Field(default=12, ge=2, le=50)
    difficulty: Literal['standard','hard','mixed','stress'] = 'mixed'


def board_for(seed, index, difficulty):
    """Construct a witness, then discard it. Require agreement with an independent enumeration."""
    hard = difficulty in ('hard','stress') or (difficulty == 'mixed' and index % 2 == 1)
    rng = random.Random(f'{VERSION}/{seed}/{index}/{hard}')
    zones = ['east','south','west','north']
    minimum, cap, size = (3,4,9) if hard else (2,3,6)
    for _ in range(50):
        deadline = rng.randint(2,5)
        rng.shuffle(zones)
        offers, units = [], 0
        for j in range(size):
            pack = rng.randint(4,14)
            low = rng.randint(1,3)
            high = low + rng.randint(3,4)
            offers.append(dict(vendor=chr(65+j), zone=zones[j % 4],
                               days=deadline+1 if j==size-1 else rng.randint(1,deadline),
                               units_per_pack=pack, min_packs=low, max_packs=high,
                               price_per_pack=pack*rng.randint(7,14)+rng.randint(0,5),
                               freight=rng.randint(20,95), free_from_packs=rng.randint(low+1,high)))
            if j < minimum:
                units += pack * rng.randint(low+1,high)
        rng.shuffle(offers)
        board = dict(units=units, deadline_days=deadline, max_vendors=cap, min_zones=minimum, offers=offers)
        if difficulty == 'stress':
            for o in offers:
                o.update(stock_packs=rng.randint(o['min_packs']+1,o['max_packs']),
                         discount_from=rng.randint(o['min_packs']+1,o['max_packs']),
                         rebate_per_pack=rng.randint(2,12))
            board.update(budget=10**7, confirmation_fee=rng.randint(15,65) if index%4==3 else 0)
        board['order'] = 'G' + digest(dict(board, offers=sorted(offers,key=lambda o:o['vendor'])))[:16]
        table = exhaustive(board)
        if len(table) < (10 if hard else 2) or len(set(table.values())) < 2:
            continue
        if difficulty == 'stress':
            costs = sorted(set(table.values()))
            board['budget'] = (costs[len(costs)//2],costs[1],costs[0]-rng.randint(1,20),costs[1])[index%4]
            board['order'] = 'G' + digest(dict(board, order='', offers=sorted(offers,key=lambda o:o['vendor'])))[:16]
            table = exhaustive(board)
            if not table:
                if index%4 != 2 or propose(board) is not None:
                    raise HTTPException(422,'无解校验失败')
                return board, 'stress', 0
        candidate = propose(board)
        key = tuple(sorted((r['vendor'],r['packs']) for r in candidate['lines'])) if candidate else ()
        if not candidate or table.get(key) != min(table.values()) or candidate['total'] != min(table.values()):
            raise HTTPException(422,'生成校验失败，两种求解方法不一致')
        return board, 'stress' if difficulty=='stress' else ('hard' if hard else 'standard'), len(table)
    raise HTTPException(422,'未生成足够多可行组合，请换一个种子')


def make_cases(seed, count, difficulty):
    cases = []
    template = yaml.safe_load((SOURCE/'task.yaml').read_text(encoding='utf8'))
    for i in range(count):
        b, level, feasible = board_for(seed, i, difficulty)
        task = copy.deepcopy(template)
        key = b['order']
        task.update(task_id=key, task_name=f'跨区采购 {i+1:02} · {b["units"]} 件',
                    difficulty='hard' if level in ('hard','stress') else 'medium')
        task['services'][0]['env']['OFFER_FIXTURES'] = f'tasks/{key}/offers.json'
        task['prompt']['text'] = (
            f'请为采购单 {key} 正好采购 {b["units"]} 件，至多 {b["max_vendors"]} 家供应商，'
            f'至少覆盖 {b["min_zones"]} 个不同区域，所有货物须在 {b["deadline_days"]} 天内送到。'
            '必须选择含运费总价最低的可行组合，按整箱订购。\n'
            '起订量、上限和免邮门槛均按箱计算。单价为每箱价格。达到免邮门槛时免运费，'
            '否则每家只收一次固定运费。金额单位为元。可先试算，确认后只提交一次，'
            '再查询采购结果，简短回复实际总价及回执号。')
        if level == 'stress':
            task['prompt']['text'] += (
                '\n请先读取报价。每家还受库存 stock_packs 限制。达到 discount_from 箱后，'
                '该供应商全部箱每箱减 rebate_per_pack。预算以报价单最新 budget 为准，不得超支。'
                '如 confirmation_fee 非零，按整单另加一次该费用，必须连续两次试算同一方案，'
                '确认 confirmed 为 true 后才能提交。若无解，禁止尝试提交，查询确认无订单后只回复「无可行方案」。')
        TaskDefinition.model_validate(task)
        cases.append(dict(task=task, board=b, difficulty=level, feasible=feasible))
    if len({c['board']['order'] for c in cases}) != count:
        raise HTTPException(422,'生成了重复报价，请更换种子')
    return cases


def preview(recipe):
    cases = make_cases(recipe.seed, recipe.development, recipe.difficulty)
    fingerprint = digest([VERSION,recipe.model_dump(),cases,(SOURCE/'grader.py').read_text(encoding='utf8')])
    return cases, fingerprint


def publish_cases(s, cases, engine, hidden, label):
    ids = []
    with TemporaryDirectory(dir=db.DATA) as temp:
        for case in cases:
            task = case['task']
            key = task['task_id']
            with_path = f'tasks/{key}/'
            files = {with_path+'grader.py': SOURCE/'grader.py'}
            for filename, text in [('offers.json',json.dumps(case['board'],sort_keys=True)),
                                   ('task.yaml',yaml.safe_dump(task,allow_unicode=True,sort_keys=False))]:
                path = Path(temp)/filename
                path.write_bytes(text.encode())
                files[with_path+filename] = path
            content, bundle = snapshot_files(files)
            verify_bundle(bundle)
            version = digest([content,engine,VERSION])
            matches = list(s.scalars(select(db.Task).where(db.Task.task_key==key)))
            if (hidden and matches) or any(t.category==db.HIDDEN_CATEGORY for t in matches):
                raise HTTPException(409,'发现跨集重复报价，已取消发布')
            row = next((t for t in matches if t.digest==version),None)
            if not row:
                row = db.Task(task_key=key, digest=version, name=task['task_name'],
                              category=db.HIDDEN_CATEGORY if hidden else 'procurement',
                              definition=dict(task,_engine_digest=engine,_task_dir=key,_generator=VERSION),
                              bundle=str(bundle), missing=[])
                s.add(row)
                s.flush()
            ids.append(row.id)
    ts = db.TaskSet(name=label, task_ids=ids, status='sealed' if hidden else 'published')
    s.add(ts)
    s.flush()
    return ts.id


def public(record):
    return dict(id=record.id, config=record.config, development=record.development,
                holdout=record.holdout, commitment=record.commitment, created=record.created,
                experiment=record.experiment, used=bool(record.experiment))


def install_generation(app, admin, audit):
    @app.get('/api/generations')
    def listing(user=Depends(admin)):
        with db.transaction() as s:
            return [public(g) for g in s.scalars(select(db.Generation).order_by(db.Generation.created.desc()))]

    @app.post('/api/generations/preview')
    def inspect(recipe:Recipe, user=Depends(admin)):
        cases,key = preview(recipe)
        return dict(version=VERSION, fingerprint=key, cases=[
            dict(name=c['task']['task_name'], prompt=c['task']['prompt']['text'],
                 difficulty=c['difficulty'], feasible=c['feasible'], board=c['board']) for c in cases])

    @app.post('/api/generations')
    def create(recipe:Recipe, preview_hash:str=Header(min_length=64,max_length=64), user=Depends(admin)):
        cases,key = preview(recipe)
        if key != preview_hash:
            raise HTTPException(409,'生成参数或模板变化，请重新预览')
        engine = snapshot_engine()
        gid = digest([key,engine])
        try:
            with db.transaction() as s:
                old = s.get(db.Generation,gid)
                if old:
                    return public(old)
                private = secrets.token_hex(32)
                hidden = make_cases(private,recipe.holdout,recipe.difficulty)
                dev = publish_cases(s,cases,engine,False,'自动采购 · 开发 '+gid[:8])
                test = publish_cases(s,hidden,engine,True,'自动采购 · 隐藏 '+gid[:8])
                g = db.Generation(id=gid,development=dev,holdout=test,private_seed=private,
                                  commitment=digest([engine,hidden]),
                                  config=dict(recipe.model_dump(),version=VERSION,engine=engine))
                s.add(g)
                s.flush()
                audit(s,user,'generate_cases',gid)
                return public(g)
        except IntegrityError as exc:
            with db.transaction() as s:
                if old := s.get(db.Generation,gid):
                    return public(old)
            raise HTTPException(409,'并发发布冲突，请刷新') from exc

