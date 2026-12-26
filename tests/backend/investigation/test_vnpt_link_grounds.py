"""Equal sums can be a coincidence: without a sign code can check, a separate reading has to find words that point at the orders."""
from datetime import date
import json
from types import SimpleNamespace

import pytest

from backend.agents.llm import LLMError
from backend.agents.people import People
from backend.contracts.models import InvestigationReport
from backend.investigation import links
from backend.investigation.grounds import LEFT_OPEN, ground_of, without_coincidences
from tests.backend.financial_intelligence.test_vnpt_named_transfers import K, row


def propose(monkeypatch, orders, credits, pairs, quote=True, others=0):
    """orders: (amount, buyer). credits: (amount, sender, text). Pairs count from 1."""
    rows = [row('sales_orders', f'O{i}', channel_order_ref=f'DH100{i}') for i in range(1, len(orders) + 1)]
    rows += [row('payments', f'P{i}', order_id=f'O{i}', amount_vnd=amount, payer_name=buyer) for i, (amount, buyer) in enumerate(orders, 1)]
    rows += [row('bank_statement', f'B{i}', amount_vnd=amount, counterparty=sender, description=text, booking_date=date(2026, 12, 10)) for i, (amount, sender, text) in enumerate(credits, 1)]
    scope = SimpleNamespace(records={f'{r.collection}:{r.key}': r for r in rows}, orders=[SimpleNamespace(order_id='O1')], people=People(),
                            is_free_credit=lambda key: True, can_pay=lambda credit, payment: True, partner_of=lambda r: None,
                            part=lambda r: r.get('amount_vnd') if r.collection == 'payments' else None, items_of=lambda key: [])
    monkeypatch.setattr(links, 'timing', lambda scope: {})
    monkeypatch.setattr(links, 'before_bill', lambda *_: False)
    monkeypatch.setattr(links, 'reconcile_all', lambda *_: dict(status='closes', others_close=others, others_left=0))
    quotes = {f'bank_statement:B{i}': [text] for i, (_, _, text) in enumerate(credits, 1)} if quote else {}
    accepted, rejected = links.checked_links([dict(source=f'bank_statement:B{b}', target=f'payments:P{p}') for b, p in pairs], scope, quotes)
    return accepted[0] if accepted else {item['reason'] for item in rejected}.pop()


STOCK = 'Chuyen khoan 24/7'
TWO, BOTH = [(300 * K, 'AN'), (200 * K, 'AN')], [(1, 1), (1, 2)]


def test_several_credits_tied_to_several_orders_are_refused_whatever_the_text(monkeypatch):
    twins = [(574 * K, 'AN'), (574 * K, 'BINH')]
    assert propose(monkeypatch, twins, [(574 * K, '', 'DH1001'), (574 * K, '', 'DH1002')], [(1, 1), (1, 2), (2, 1), (2, 2)]) == 'mixed_group'


@pytest.mark.parametrize('sender, text, ground', [
    ('AN', STOCK, 'sender_bought_all'), ('BINH', STOCK, None), ('', STOCK, None), ('BINH', 'tien do cho vo', None),
    ('BINH', 'tra don 1001 va 1002', 'order_code'), ('AN', 'tra don 1001 va 1002', 'order_code')])
def test_the_first_rule_that_holds_gives_the_reason(monkeypatch, sender, text, ground):
    assert ground_of(propose(monkeypatch, TWO, [(500 * K, sender, text)], BOTH)) == ground


def test_the_buyer_of_one_order_is_not_the_buyer_of_all(monkeypatch):
    assert ground_of(propose(monkeypatch, [(300 * K, 'AN'), (200 * K, 'BINH')], [(500 * K, 'AN', STOCK)], BOTH)) is None


class Reader:
    model = 'thu'

    def __init__(self, answer):
        self.answer, self.seen = answer, []

    def complete(self, agent, messages, tools, *, timeout):
        self.seen.append(json.loads(messages[1]['content']))
        if self.answer is None:
            raise LLMError('down')
        return dict(content=json.dumps(self.answer))


def reviewed(group, text, answer):
    records = {'bank_statement:B1': dict(source_text=text), 'sales_orders:O1': dict(order_ref='DH1001', items=['1 x Vay']), 'sales_orders:O2': dict(order_ref='DH1002')}
    tools = SimpleNamespace(allowed_records=records, shop_memory=lambda: ([dict(statement='Quy ước')], 0), sensitive=set(), scope=SimpleNamespace(case=SimpleNamespace(merchant_id='M')))
    report = InvestigationReport('R', 'C', 'M', 'REL', [], 'verified', 'alternative_suspected', dict(accountant='Ghép', owner='Ghép'), [], [], [], None, None, [], [], [], [], 'ai',
                                 'thu', 'v', None, dict(proposed_links=[group]))
    reader = Reader(answer)
    return without_coincidences(report, tools, reader), reader.seen


@pytest.mark.parametrize('answer, kept', [
    (dict(chi_ra_don=True, trich='CHO VỢ'), True), (dict(chi_ra_don=False, trich=''), False),
    (dict(chi_ra_don=True, trich='don 1001'), False), (dict(chi_ra_don=True, trich=' '), False), (None, False)])
def test_a_match_stays_only_when_the_reader_quotes_words_that_are_there(monkeypatch, answer, kept):
    left, seen = reviewed(propose(monkeypatch, TWO, [(500 * K, 'BINH', 'ck cho vợ')], BOTH), 'ck cho vợ', answer)
    assert bool(left.trace['proposed_links']) is kept and 'DH1002' in json.dumps(seen[0]) and seen[0]['quy_uoc'] == ['Quy ước']
    assert kept or (left.explanation['accountant'] == LEFT_OPEN and left.ai_assessment == 'insufficient'
                    and {row['reason'] for row in left.trace['coincidences_refused']} == {'only_sums_agree'})


def test_nobody_is_asked_when_code_has_a_reason(monkeypatch):
    left, seen = reviewed(propose(monkeypatch, TWO, [(500 * K, 'AN', STOCK)], BOTH), STOCK, None)
    assert left.trace['proposed_links'][0]['ground'] == 'sender_bought_all' and not seen


@pytest.mark.parametrize('text, near', [('CK DH2001 VA DH1002', True), ('CK DH1001 VA DH100', True), ('CK DH101 DH1002', True), (STOCK, False), ('CK DH1001', False)])
def test_a_code_one_slip_away_is_a_hint_for_exactly_these_orders(monkeypatch, text, near):
    group = propose(monkeypatch, TWO, [(500 * K, 'BINH', text)], BOTH)
    assert ('near_code' in group['clues']) is near


def test_a_slip_that_spells_another_order_points_nowhere(monkeypatch):
    group = propose(monkeypatch, [*TWO, (90 * K, 'CHI')], [(500 * K, 'BINH', 'CK DH1001 DH1003')], BOTH)
    assert 'near_code' not in group['clues']


@pytest.mark.parametrize('meant, kept', [('O1', True), ('O2', False), (None, False)])
def test_a_rival_of_the_same_amount_is_read_beside_the_proposed_order(meant, kept):
    """The reader sees both orders and is not told which one was proposed."""
    text = 'ck hang Sen'
    records = {'bank_statement:B1': dict(source_text=text), 'sales_orders:O1': dict(items=['1 x Ao dai']), 'sales_orders:O2': dict(items=['1 x Non la'])}
    tools = SimpleNamespace(allowed_records=records, shop_memory=lambda: ([dict(statement='"Sen" la ao dai')], 0), sensitive=set(), scope=SimpleNamespace(case=SimpleNamespace(merchant_id='M')))
    seen = []

    class Picks(Reader):
        def complete(self, agent, messages, tools, *, timeout):
            seen.append(json.loads(messages[1]['content']))
            goods = {'O1': '1 x Ao dai', 'O2': '1 x Non la'}.get(meant)
            name = next((name for name, order in seen[-1]['don'].items() if goods in order['items']), '')
            return dict(content=json.dumps(dict(don=name, trich='Sen' if name else '')))
    group = dict(links=[dict(source='bank_statement:B1', target='payments:P1', order='sales_orders:O1')], clues=[], after_fee=False, support=[], checks=dict(rivals=['sales_orders:O2']))
    report = InvestigationReport('R', 'C', 'M', 'REL', [], 'verified', 'alternative_suspected', dict(accountant='x', owner='x'), [], [], [], None, None, [], [], [], [], 'ai', 'thu', 'v', None, dict(proposed_links=[group]))
    result = without_coincidences(report, tools, Picks(None))
    assert bool(result.trace['proposed_links']) is kept and len(seen[0]['don']) == 2
