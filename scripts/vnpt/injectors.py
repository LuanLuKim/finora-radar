"""Traced faults on a clean world. Every change names the source it touches and the sources it leaves alone."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from .population import World, order_id, rng_for


def _log(world: World, kind: str, index: int | None, field: str, before, after, changed, kept) -> None:
    world.mutations.append(dict(mutation_id=f'MUT-{len(world.mutations) + 1:03d}', kind=kind,
        order_id=order_id(world, index) if index is not None else None, field=field, before=before, after=after,
        sources_changed=list(changed), sources_kept=list(kept)))


def _edit(world: World, index: int, kind: str, field: str, value, changed, kept) -> None:
    before = getattr(world.sales[index], field)
    world.sales[index] = replace(world.sales[index], **{field: value})
    _log(world, kind, index, field, before, value, changed, kept)


def rename_codes(world: World) -> None:
    """The partner starts to print a prefix on one rail. Money and transaction ids do not change."""
    change = world.config['code_change']
    for index, sale in enumerate(world.sales):
        if sale.rail == change['rail'] and sale.at.date() >= date.fromisoformat(change['effective_from']):
            _edit(world, index, 'CODE_FORMAT', 'partner_code', change['prefix'] + sale.partner_code,
                  ('payments', 'settlement_lines'), ('sales_orders', 'bank_statement'))


def money_faults(world: World) -> None:
    plans = {plan['merchant_id']: plan for plan in world.merchants}
    for index, sale in enumerate(world.sales):
        slot = sale.slot.split('/')[1]
        if slot == 'november':
            _edit(world, index, 'NOT_SETTLED', 'settled', False, ('settlements', 'settlement_lines', 'bank_statement'),
                  ('sales_orders', 'payments'))
        elif slot == 'shared':
            _edit(world, index, 'CREDIT_NOT_SEEN', 'credited', False, ('bank_statement',),
                  ('settlements', 'settlement_lines', 'payments'))
        elif slot == 'twice':
            _edit(world, index, 'CAPTURED_TWICE', 'captures', 2, ('payments', 'settlement_lines', 'bank_statement'),
                  ('sales_orders',))
    for mid, plan in plans.items():
        if plan['overcharge']:
            wanted = f'{mid}/q2/0' if plan['named'] else f'{mid}/qr/0'
            index = next(i for i, sale in enumerate(world.sales) if sale.slot == wanted)
            _edit(world, index, 'FEE_ABOVE_CONTRACT', 'extra_fee', plan['overcharge'],
                  ('settlement_lines', 'bank_statement'), ('merchant_provider_contracts',))
        if plan.get('stray'):
            rng = rng_for(world.seed, world.split, mid, 'stray')
            row = dict(merchant_id=mid, day=date(2026, 11, 10) + timedelta(days=rng.randrange(10)), amount=plan['stray'],
                       who='Nguoi gui mo phong', memo='Chuyen tien', e2e='')
            world.stray_credits.append(row)
            _log(world, 'CREDIT_WITHOUT_ORDER', None, 'bank_statement', None, plan['stray'], ('bank_statement',), ('payments',))


def inject(world: World) -> World:
    rename_codes(world)
    money_faults(world)
    return world


def late_credit_arrives(world: World) -> World:
    """E6. A later observation of the same facts in which the missing bank credit is now on file."""
    later = replace(world, sales=[replace(s, credited=True) for s in world.sales], mutations=list(world.mutations),
                    stray_credits=list(world.stray_credits))
    return later
