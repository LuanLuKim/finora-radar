"""One table cannot show its own mistake: skip what is not ready, ask for a second source in time, and say when an answer is provisional."""
import json
from dataclasses import replace

import pytest
from tests_vnpt_mei import CASE, STATES, T1, T2, TWO, allocation, entry, invoice, row, state, world

from backend.investigation import complaint_words, mei, mei_questions

SAME, APART = [allocation('T1', 'I1'), allocation('T2', 'I1')], [allocation('T1', 'I1'), allocation('T2', 'I2')]
BILLS = [invoice('T1', 'I1'), invoice('T2', 'I2')]


def run(*rows, amount=500_000, memory=None, states=None, refs=(None, None), **options):
    case = replace(CASE, amount_vnd=amount, notices=tuple((n, at, ref) for (n, at, _), ref in zip(CASE.notices, refs)))
    rows = [replace(r, fields=dict(r.fields, amount_vnd=amount)) if r.kind == 'mei_ledger' else r for r in rows]
    return mei.investigate(world(*rows, states=states), case, memory or mei.Memory(), **options)


def without(name):
    return [s for s in STATES if not s.key.startswith(name)]


def taught(partner, wrong, cases=60, says=None):
    memory = mei.Memory()
    case = replace(CASE, partner_id=partner)
    for i in range(cases):
        memory.compare(case, 'ALLOCATION', i < wrong)
        for v in mei.LINKED:
            memory.confirm(case, v)
            memory.hear(v, says and says[v])
    return memory


def test_a_source_that_is_not_ready_is_named_without_reading_it():
    old = without('ALLOCATION') + [state('ALLOCATION', period='2026-10')]
    index = world(*TWO, *SAME, *BILLS, states=old)
    assert mei.unready(index, CASE) == {'ALLOCATION': 'STALE'}
    out = mei.investigate(index, CASE, mei.Memory(), known=mei.unready(index, CASE))
    assert 'ALLOCATION' not in [s['source'] for s in out['steps']] and out['result']['verdict'] == 'TWO_OBLIGATIONS'
    assert mei.unready(world(*TWO, states=[]), CASE) == dict.fromkeys(mei.SOURCES, 'UNAVAILABLE')


@pytest.mark.parametrize('amount, sources, verdict', [(999_999, 1, 'DOUBLE_CHARGE'), (1_000_000, 2, None)])
def test_a_large_amount_needs_two_sources_and_a_clash_stays_open(amount, sources, verdict):
    out = run(*TWO, *SAME, *BILLS, amount=amount, second_from=1_000_000)
    read = [s['source'] for s in out['steps'] if s['source'] in ('ALLOCATION', 'INVOICES')]
    assert len(read) == sources and out['result']['verdict'] == verdict
    assert (out['second'] or {}).get('reason') == ('AMOUNT' if sources == 2 else None)


def test_a_missing_second_source_leaves_a_provisional_answer():
    out = run(*TWO, *SAME, amount=2_000_000, second_from=1_000_000, states=without('INVOICES'))
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['provisional'] == 'links'
    both = run(*TWO, *SAME, invoice('T1', 'I1'), invoice('T2', 'I1'), amount=2_000_000, second_from=1_000_000)
    assert both['result']['two_sources'] and both['result']['provisional'] is None


def test_one_charge_seen_in_one_ledger_is_provisional_even_when_one_receipt_is_sent_twice():
    assert run(entry('T1', T1))['result']['provisional'] == 'charges'
    assert run(entry('T1', T1), refs=('T1', 'T1'))['result']['provisional'] == 'charges'


def test_a_partner_whose_table_often_slips_is_asked_twice():
    rows, limits = (*TWO, *SAME, *BILLS), dict(second_from=1_000_000, doubt_from=.05)
    assert run(*rows, memory=taught(CASE.partner_id, 0), **limits)['second'] is None
    out = run(*rows, memory=taught(CASE.partner_id, 12), **limits)
    assert out['second']['reason'] == 'DOUBT' and out['second']['slips'] == [12, 60] and out['result']['verdict'] is None
    assert run(*rows, memory=taught('P99', 1), **limits)['second'] is None              # another partner's slips weigh little here


def test_the_words_of_the_customer_raise_the_doubt_but_never_decide():
    usual, rows = {'DOUBLE_CHARGE': 'ONE', 'TWO_OBLIGATIONS': 'TWO'}, (*TWO, *APART, *BILLS)
    memory, limits = taught(CASE.partner_id, 1, says=usual), dict(doubt_from=.05)
    assert run(*rows, memory=memory, **limits)['second'] is None and run(*rows, memory=memory, says='TWO', **limits)['second'] is None
    out = run(*rows, memory=memory, says='ONE', **limits)
    assert out['second']['reason'] == 'DOUBT' and out['second']['says'] == 'ONE'
    assert out['result']['verdict'] == 'TWO_OBLIGATIONS' and out['result']['two_sources']     # two tables agree, the words do not win


def test_learning_can_only_add_a_source():
    calm = taught(CASE.partner_id, 0, cases=5000)
    assert run(*TWO, *SAME, *BILLS, amount=1_000_000, memory=calm, second_from=1_000_000, doubt_from=.05)['second']['reason'] == 'AMOUNT'


def test_one_table_is_a_witness_only_when_it_is_ready_and_complete():
    say = lambda *rows, **kw: mei.witness(world(*TWO, *rows, **kw), CASE, 'ALLOCATION', ('T1', 'T2'))
    assert say(*SAME) == 'DOUBLE_CHARGE' and say(*APART) == 'TWO_OBLIGATIONS'
    assert say(SAME[0]) is None and say(*SAME, states=without('ALLOCATION')) is None


class Fake:
    model = 'fake'

    def __init__(self, content):
        self.content, self.seen = content, []

    def complete(self, agent, messages, tools, *, timeout):
        self.seen.append(messages[-1]['content'])
        keys = {'mei-statement': ('khach_noi', 'trich')}.get(agent)
        if not self.content.startswith('{'):
            return dict(content=self.content)
        full = json.loads(self.content)
        return dict(content=json.dumps({k: v for k, v in full.items() if (k in ('khach_noi', 'trich')) == bool(keys)}, ensure_ascii=False))


def read(text, content):
    return complaint_words.read(text, llm=Fake(content), mode='live')


def said(label='KHONG', quote='', unsure=False, amount=None, amount_quote='', back=None, back_quote=''):
    return json.dumps(dict(khach_noi=label, trich=quote, tu_mau_thuan=unsure, so_tien=amount, trich_so_tien=amount_quote, da_hoan=back, trich_hoan=back_quote), ensure_ascii=False)


def test_words_are_used_only_with_a_quote_that_is_really_there():
    text = 'Tôi chỉ mua một đơn 150k mà bị trừ hai lần, chưa thấy hoàn.'
    assert read(text, said('MOT', 'chỉ mua một đơn'))['says'] == 'ONE'
    assert read(text, said('MOT', 'tôi thề là một đơn'))['reason'] == 'QUOTE_NOT_FOUND' and read(text, said('MOT'))['says'] is None
    assert read(text, said())['says'] is None and read(text, said('BA', 'một đơn'))['reason'] == 'MALFORMED_ANSWER'
    assert read(text, 'xin lỗi')['reason'] == 'MALFORMED_ANSWER' and complaint_words.read(text, mode='off')['reason'] == 'MODEL_OFF'
    full = read(text, said(amount=150_000, amount_quote='150k', back=False, back_quote='chưa thấy hoàn'))
    assert (full['amount_vnd'], full['refunded']) == (150_000, False)
    assert read(text, said(amount=900_000, amount_quote='900k', back=True, back_quote='đã hoàn'))['amount_vnd'] is None
    both = read(text, said('MOT', 'một đơn', unsure=True))
    assert both['unsure'] and both['says'] is None


def test_personal_text_is_not_sent():
    llm = Fake('{}')
    out = complaint_words.read('Địa chỉ nhà tôi ở số 5 đường Láng, tôi mua một đơn.', llm=llm, mode='live')
    assert out['reason'] == 'LOOKS_PERSONAL' and llm.seen == []


# ------------------------------------------------------------------------------------------------ everybody may be wrong
def bank(txn, at):
    return row('mei_bank', f'B-{txn}', account='ACC-1', txn_id=txn, amount_vnd=500_000, at=at)


def asked(*rows, refs=(None, None), claims=(), receipts=(), **options):
    index = world(*rows)
    case = replace(CASE, notices=tuple((n, at, ref) for (n, at, _), ref in zip(CASE.notices, refs)))
    out = mei.investigate(index, case, mei.Memory(), **options)
    records = {r.id: r for r in index.rows.values()}
    return out, [(q['kind'], q['to']) for q in mei_questions.questions(case, dict(out, incomplete=out['result']['incomplete']), records, claims, receipts)]


def test_a_ledger_that_lost_a_line_is_found_by_a_reference_and_the_bank_together():
    out, found = asked(entry('T1', T1), bank('T1', T1), bank('T2', T2), *SAME, refs=('T1', 'T2'))
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['incomplete'] == dict(source='LEDGER', missing=['T2'])
    assert [k for k, _ in found] == ['INCOMPLETE']


def test_a_wrong_reference_alone_never_creates_a_second_charge():
    out, found = asked(entry('T1', T1), bank('T1', T1), refs=('T1', 'NHAM'))
    assert out['result']['charged_times'] == 1 and out['result']['provisional'] == 'reference' and found == [('REFERENCE', mei_questions.CUSTOMER)]
    alone, _ = asked(entry('T1', T1), refs=('T1', 'NHAM'))                         # with nobody to confirm the ledger the case stays open
    assert alone['result']['verdict'] is None and alone['stop_reason'] == 'CONFLICT'


def test_a_bank_line_without_a_matching_reference_does_not_overrule_the_ledger():
    out, found = asked(entry('T1', T1), bank('T1', T1), bank('T2', T2), refs=('T1', 'NHAM'))
    assert out['result']['verdict'] is None and {k for k, _ in found} == {'COUNT', 'REFERENCE'}


def test_two_tables_that_disagree_send_one_question_to_each_owner():
    _, found = asked(*TWO, *SAME, *BILLS, cross_check=True)
    assert found == [('TABLES', mei.SOURCES['ALLOCATION'].provider), ('TABLES', mei.SOURCES['INVOICES'].provider)]


@pytest.mark.parametrize('rows, claim, kinds', [
    ((*TWO, *APART), dict(says='ONE'), ['WORDS']), ((*TWO, *SAME), dict(says='TWO'), ['WORDS']), ((entry('T1', T1),), dict(says='TWO'), ['WORDS']),
    ((*TWO, *APART), dict(says='TWO'), []), ((*TWO, *SAME), dict(says='ONE', amount_vnd=500_000, refunded=False), []),
    ((*TWO, *SAME), dict(amount_vnd=50_000), ['AMOUNT']), ((*TWO, *SAME), dict(refunded=True), ['REFUND']), ((*TWO, *SAME), dict(unsure=True), ['SELF'])])
def test_the_customer_is_asked_again_and_the_answer_stays(rows, claim, kinds):
    plain, _ = asked(*rows)
    out, found = asked(*rows, claims=[claim])
    assert [k for k, _ in found] == kinds and out['result'] == plain['result']


def test_a_changed_story_and_a_foreign_receipt_are_asked_about():
    _, found = asked(*TWO, *SAME, claims=[dict(says='TWO'), dict(says='ONE')], receipts=[dict(matches=False)])
    assert [k for k, _ in found] == ['CHANGED', 'RECEIPT']


# ------------------------------------------------------------------------------------------------ a table without the entries, and odd refunds
def refund(key, txn, amount=500_000, **extra):
    return row('mei_reversals', key, txn_id=txn, amount_vnd=amount, **extra)


@pytest.mark.parametrize('rows, first, silent', [((bank('T1', T1), bank('T2', T2)), 'LEDGER', 'LEDGER'), (TWO, 'BANK', 'BANK')])
def test_a_table_with_no_entry_at_all_sends_the_case_to_the_other_one(rows, first, silent):
    order = (first, *(s for s in mei.SOURCES if s != first))
    out, found = asked(*rows, *SAME, order=order)
    assert {s['source'] for s in out['steps']} == {'LEDGER', 'BANK'} and out['stop_reason'] == 'CONFLICT' and out['result']['verdict'] is None
    assert found == [('COUNT', mei.SOURCES[silent].provider)] * 2


def test_an_empty_ledger_is_set_aside_when_notices_and_bank_name_the_same_entries():
    out, found = asked(bank('T1', T1), bank('T2', T2), *SAME, refs=('T1', 'T2'))
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['incomplete'] == dict(source='LEDGER', missing=['T1', 'T2'])
    assert [k for k, _ in found] == ['INCOMPLETE']


def test_when_nobody_has_an_entry_the_customer_is_asked():
    out, found = asked()
    assert out['result']['verdict'] is None and [s['source'] for s in out['steps']] == ['LEDGER', 'BANK'] and found == [('NO_CHARGE', mei_questions.CUSTOMER)]
    out, found = asked(refs=('T1', 'T2'))
    assert out['result']['foreign'] == [] and [k for k, _ in found] == ['NO_CHARGE']


def test_a_failed_refund_gives_nothing_back():
    out = run(*TWO, refund('R1', 'T2', status='failed'), *SAME)
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['returned_vnd'] == 0 and out['result']['review_refund_vnd'] == 500_000
    assert run(*TWO, refund('R1', 'T2', status='completed'))['result']['verdict'] == 'REVERSED'
    assert run(*TWO, refund('R1', 'T2', status='pending'), *SAME)['result']['verdict'] is None


@pytest.mark.parametrize('rows', [(refund('R1', 'T1'), refund('R2', 'T2')), (refund('R1', 'T2'), refund('R2', 'T2'))])
def test_more_money_back_than_one_charge_is_asked_about(rows):
    out, found = asked(*TWO, *rows)
    if rows[0].fields['txn_id'] == rows[1].fields['txn_id']:
        assert out['result']['verdict'] is None and out['result']['needs'] == 'reversal'
        assert out['result']['net_vnd'] is None
        assert [m['source'] for m in out['result']['missing']] == ['REVERSALS']
    else:
        assert out['result']['verdict'] == 'REVERSED' and out['result']['net_vnd'] == 0
        assert found == [('REFUND', mei.SOURCES['REVERSALS'].provider)]
    assert asked(*TWO, refund('R1', 'T2'))[1] == []
