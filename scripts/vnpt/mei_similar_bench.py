"""For complaints that stay open, does the count over similar verified cases point at the true answer more often than simpler counts?

python -B -m scripts.vnpt.mei_similar_bench --out var/vnpt/mei-similar.json
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from .build import ROOT
from .mei_world import WORLDS, make

from backend.investigation import mei, mei_similar                                  # noqa: E402
from backend.orchestrator.mei import complaint_of, index_of, learn_case             # noqa: E402


def observed(case: dict, memory: mei.Memory) -> tuple[dict, dict]:
    c = complaint_of(case['complaint'])
    run = mei.investigate(index_of(case['rows'], case['complaint']['as_of']), c, memory)
    return run, mei_similar.facts(run, *c.context)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=10)
    parser.add_argument('--out', type=Path, default=ROOT / 'var/vnpt/mei-similar.json')
    args = parser.parse_args()
    report = {}
    for world in ('theo_cong', 'dong_deu'):
        n = Counter()
        for seed in range(401, 401 + args.seeds):
            memory, train = mei.Memory(), make(world, seed + 5000, 500, 'train')
            for c in train:
                learn_case(memory, c, c['truth']['verdict'])
            past = [dict(facts=observed(c, memory)[1], verified=c['truth']['verdict']) for c in train]
            top = lambda rows: Counter(rows).most_common(1)[0][0]
            for c in make(world, seed, 600, 'holdout'):
                run, facts = observed(c, memory)
                if run['result']['verdict'] is not None:
                    continue
                truth, left = c['truth']['verdict'], set(run['result']['open'])
                partner = [h['verified'] for h in past if h['facts']['partner_id'] == facts['partner_id']]
                n['open'] += 1
                n['all'] += top([h['verified'] for h in past]) == truth
                n['partner'] += top(partner) == truth
                n['partner_not_ruled_out'] += top([v for v in partner if v in left] or partner) == truth
                found = mei_similar.precedent(facts, past)
                n['shown'] += found is not None
                if found:
                    n['shown_right'] += next(iter(found['verdicts'])) == truth
                    n['partner_when_shown'] += top([v for v in partner if v in left] or partner) == truth
        report[world] = dict(n)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(source='synthetic', worlds=report), indent=1) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
