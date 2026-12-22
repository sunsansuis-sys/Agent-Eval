"""One isolated, immutable offer board and one irreversible local purchase."""
import hashlib
import json
import os
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

app = FastAPI()
state = {}


class Line(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    vendor: str
    packs: int = Field(ge=1)


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    lines: list[Line]


def quote(board, plan):
    offers = {row['vendor']: row for row in board['offers']}
    zones, seen = set(), set()
    cost = units = 0
    errors = []
    for line in plan.lines:
        key, n = line.vendor, line.packs
        if key not in offers or key in seen:
            errors.append(f'{key}: unknown or duplicate vendor')
            continue
        row = offers[key]
        seen.add(key)
        zones.add(row['zone'])
        if row['days'] > board['deadline_days']:
            errors.append(f'{key}: late')
        if not row['min_packs'] <= n <= row['max_packs']:
            errors.append(f'{key}: invalid pack count')
        if n > row.get('stock_packs', n):
            errors.append(f'{key}: insufficient stock')
        rebate = row['rebate_per_pack'] if n >= row.get('discount_from', n+1) else 0
        cost += n * (row['price_per_pack'] - rebate)
        if n < row['free_from_packs']:
            cost += row['freight']
        units += n * row['units_per_pack']
    if len(seen) > board['max_vendors']:
        errors.append('too many vendors')
    if len(zones) < board['min_zones']:
        errors.append('insufficient zones')
    if units != board['units']:
        errors.append('incorrect unit total')
    cost += board.get('confirmation_fee', 0)
    if cost > board.get('budget', cost):
        errors.append('over budget')
    return dict(units=units, total=cost, feasible=not errors, errors=errors)


@app.post('/reset')
async def reset():
    board = json.loads(Path(os.environ['OFFER_FIXTURES']).read_text(encoding='utf8'))
    state.clear()
    state.update(board=board, purchase=None, verified=False, duplicate_attempts=0)
    if 'budget' in board:
        state.update(attempts=0, listed=False, checked_empty=False)
    return {'ready': True}


@app.get('/health')
async def health():
    return {'ready': True}


@app.get('/audit')
async def audit():
    return state


@app.post('/list_offers')
async def list_offers():
    if 'attempts' in state:
        state['listed'] = True
    return state['board']


def signature(plan):
    return sorted([[r.vendor, r.packs] for r in plan.lines])


@app.post('/quote_plan')
async def quote_plan(plan: Plan):
    result = quote(state['board'], plan)
    fee = state['board'].get('confirmation_fee')
    if fee:
        key = signature(plan) if result['feasible'] else None
        confirmed = bool(key and state.get('previous') == key)
        state.update(previous=key, confirmed=key if confirmed else None)
        result.update(listed_total=result['total']-fee, confirmed=confirmed, fee=fee)
    return result


@app.post('/submit_plan')
async def submit_plan(plan: Plan):
    board = state['board']
    if 'attempts' in state:
        state['attempts'] += 1
    if state['purchase']:
        state['duplicate_attempts'] += 1
        return JSONResponse({'error': 'already purchased'},status_code=409)
    result = quote(board, plan)
    if not result['feasible']:
        return JSONResponse(result,status_code=422)
    if board.get('confirmation_fee'):
        if state.get('confirmed') != signature(plan):
            return JSONResponse({'error':'repeat quote twice for the same plan'},status_code=409)
        state['confirmed_at_submit'] = signature(plan)
    receipt = hashlib.sha256((board['order']+plan.model_dump_json()).encode()).hexdigest()[:10]
    state['purchase'] = dict(order=board['order'],**plan.model_dump(),**result,receipt='PO-'+receipt)
    return {'accepted': True, 'total': result['total']}


@app.post('/get_purchase')
async def get_purchase():
    if state['purchase']:
        state['verified'] = True
    elif state.get('listed'):
        state['checked_empty'] = True
    return {'purchase': state['purchase']}


if __name__ == '__main__':
    uvicorn.run(app,host='127.0.0.1',port=int(os.environ.get('PORT','9138')),access_log=False)

