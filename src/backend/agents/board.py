"""A presentation choice has no authority over the decision or its facts."""
from dataclasses import replace

from .schema import check_schema

VERSION = 'board.v1'
CASE = ('owner', 'timing', 'approval', 'evidence')
CASE_TEMPLATES = {'claim': 'claim', 'refund': 'refund', 'wait_and_recheck': 'wait',
             'request_data': 'evidence', 'book_correction': 'books', 'no_action': 'monitor',
             'chargeback_response': 'response'}


def board_prompt(prompt):
    mapping = ', '.join(f'{k} -> {v}' for k, v in CASE_TEMPLATES.items())
    return replace(prompt, system=prompt.system + f"""

## Additional JSON field {VERSION}
Include "board" with only template, wording, emphasis, blocks, refs.
Select template by action_kind: {mapping}.
Use wording "direct" for an action headline or "cautious" for a verification-first headline.
Order the following fact references as an array of strings in blocks: {', '.join(CASE)}.
Select one of those strings as emphasis. Choose up to two exact source_records keys for refs, most useful first.
Use only these IDs, never enter values, labels, names, markup or links in the board.
""")


def checked_board(raw, choice, source, *, records=None):
    """Validate separately so a bad layout cannot discard a verified option."""
    template = CASE_TEMPLATES[choice]
    block = dict(type='string', enum=list(CASE))
    schema = dict(type='object', additionalProperties=False,
                  required=['template', 'wording', 'emphasis', 'blocks', 'refs'],
                  properties=dict(template=dict(const=template),
                                  wording=dict(enum=['direct', 'cautious']), emphasis=block,
                                  blocks=dict(type='array', minItems=1, maxItems=len(CASE), items=block),
                                  refs=dict(type='array', maxItems=2, items=dict(type='string'))))
    default = dict(template=template, wording='direct', blocks=list(CASE), emphasis=CASE[0], refs=[])
    if source != 'ai':
        return default, 'rules'
    if not check_schema(raw, schema):
        return default, 'invalid_layout' if raw is not None else 'omitted'
    if any(key not in (records or {}) for key in raw['refs']):
        return default, 'unknown_reference'
    return dict(raw, blocks=list(dict.fromkeys([*raw['blocks'], *CASE])),
                refs=list(dict.fromkeys(raw['refs']))), 'accepted'
