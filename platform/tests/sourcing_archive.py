"""Offline verification and evidence export for the matched procurement experiment."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from agent_eval.graders.sourcing import SourcingGrader, assess
from agent_eval.trace.reader import load_trace
from eval_platform.experiments.plan import SOURCING
from eval_platform.experiments.report import SOURCING_ARMS, sourcing_effects
from eval_platform.experiments.versions import strategy


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def verify(root, group, record):
    """Recompute decision from the actual audit, independent of report aggregation."""
    folder = root / 'artifacts' / group['id'] / record['id'] / record['attempt']
    spec = read(folder / 'spec.json')
    model = spec['config']['model']
    assert model['model_id'] == 'deepseek-flash' and model['temperature'] == 0
    assert model['extra_body'] == {'thinking': {'type': 'disabled'}, 'max_tokens': 4096}
    assert (spec['max_turns'], spec['timeout'], spec['trials'], spec['concurrency']) == (8,360,3,2)
    assert spec['strategy'] == group['strategy'] == read(folder / 'strategy.json')
    assert spec['harness'] == group['harness']
    assert spec['engine_digest'] == group['engine']
    assert spec['task_digests'] == group['task_digests']
    assert spec['protocol'] == 'sourcing-v1'
    trace, = (folder / 'traces').glob('*.jsonl')
    start, messages, dispatches, _, end, audits = load_trace(trace)
    assert start.task_id == record['business']['order'] == spec['task_dir']
    board = read(ROOT / 'agent_eval' / 'tasks' / start.task_id / 'offers.json')
    assert audits['sourcing']['board'] == board
    facts = assess(SimpleNamespace(task_id=start.task_id), audits['sourcing'],
                   SourcingGrader._get_final_assistant_text(messages))
    assert record['business'] == facts and record['passed'] == (not facts['issues'])
    assert record['turns'] == end.total_turns
    assert [t['name'] for t in record['tools']] == [e.tool_name for e in dispatches]
    for event, tool in zip(dispatches, record['tools']):
        assert event.advice == tool.get('allocation')
        if event.tool_name == 'list_offers':
            assert bool(event.advice) == bool(group['harness'].get('allocation'))
        if tool.get('quote'):
            for k in ('total','feasible','units'):
                assert tool['quote'][k] == event.response_body.get(k)
    calls = [e for e in map(json.loads, (folder / 'telemetry.jsonl').read_text(encoding='utf8').splitlines())
             if e['type'] == 'llm_request']
    assert 1 <= len(calls) <= 8
    assert all(e['role'] == 'agent' and e['model'] == model['model_id'] for e in calls)
    assert [e['finish_reason'] for e in calls] == record['finishes']
    for k in ('input_tokens','output_tokens'):
        assert record[k] == sum(e[k] for e in calls)
    assert record['tokens'] == record['input_tokens'] + record['output_tokens']
    rates = group['prices']['rates'][model['model_id']]
    cost = sum(record[k+'_tokens'] * rates[k] for k in ('input','output')) / 1_000_000
    assert abs(cost-record['cost']) < 1e-9


def merge(main, reference, output):
    if not __debug__:
        raise RuntimeError('Verification requires Python assertions enabled')
    report = read(main / 'sourcing-2x2-deepseek-flash.json')
    ref = read(reference / 'sourcing-v1-reference.json')
    assert report['plan']['factor'] == 'allocation_2x2'
    assert report['settings']['ordered_arms'] == list(SOURCING_ARMS)
    assert report['paired'] == len(report['entries']) == len(ref['entries']) == 18
    report['factorial'] = sourcing_effects(report['entries'])
    assert report['factorial']['matched'] == 18
    # The extra v1 rerun is never used to estimate the factorial effects.
    report['reference'] = ref.pop('reference')
    references = {(e['reference']['business']['order'], e['reference']['trial']):e['reference']
                  for e in ref.pop('entries')}
    report['reference_experiment'] = ref
    expected = {(order, trial) for order in SOURCING for trial in range(1,4)}
    assert set(references) == expected
    for e in report['entries']:
        order = e['baseline']['business']['order']
        assert e['split'] == SOURCING[order]['split']
        e['reference'] = references[order, e['baseline']['trial']]
    arms = [*SOURCING_ARMS, 'reference']
    for arm, prompt in zip(arms, ['base','base','quote-stop-v2','quote-stop-v2','allocation-stop-v1']):
        group = report[arm]
        assert group['strategy'] == strategy(prompt, 'none', 'http')
        assert bool(group['harness'].get('allocation')) == (arm in ('calculator','candidate','reference'))
        for key in ('model','protocol','engine','prices','prompt_digest','dependencies'):
            assert group[key] == report['baseline'][key]
        assert sorted(group['task_digests'].values()) == sorted(report['baseline']['task_digests'].values())
        for row in report['entries']:
            verify(reference if arm=='reference' else main, group, row[arm])
        runs = [row[arm] for row in report['entries']]
        assert sum(r['tokens'] for r in runs) == group['usage']['known_tokens']
        assert abs(sum(r['cost'] for r in runs) - group['usage']['cost']) < 1e-8
        print(arm, 'passed', sum(r['passed'] for r in runs), 'of', len(runs), group['usage']['cost'])
    encoded = json.dumps(report, ensure_ascii=False, separators=(',',':'))
    assert not any(k in encoded.lower() for k in ('api_key','reasoning_content','authorization','bearer ','sk-'))
    output.write_text(encoded+'\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('main', type=Path)
    parser.add_argument('reference', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    merge(args.main, args.reference, args.output)

