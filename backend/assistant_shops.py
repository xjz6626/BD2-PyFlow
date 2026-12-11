"""Current permanent shops, reviewed finite purchases and currency reserves.

Only CashShopTable groups belong here. EventShopTable schedules keep their
existing adapter. No login or mutation runs while building a panel or preview.
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from assistant_daily_rewards import checked
from assistant_events import balance, payment, reward_items
from durable_file import replace_file
from game_catalog import CURRENCIES
from game_workflows import WorkflowFailure
from shop_reward_audit import potential_types, snapshot as reward_snapshot, verify as verify_reward_inventory


WALLET_FIELDS = {2: 'jewelry', 3: 'free_jewelry', 4: 'gold', 16: 'medal',
    18: 'evil_castle_coin', 20: 'mileage', 22: 'hope_powder', 39: 'guild_coin',
    40: 'cafeteria_coin', 43: 'mini_game_coin', 44: 'my_room_deco_coin',
    54: 'fishing_coin', 60: 'colosseum_coin', 68: 'equip_mileage', 70: 'ib_gold'}
LIMIT_NAMES = {0: '不限购', 1: '每日', 2: '每周', 3: '每月', 4: '账号限购'}


def wallet_values(user):
    return {str(kind) + ':0': int(getattr(user, field)) for kind, field in WALLET_FIELDS.items()
            if user is not None and hasattr(user, field)}


def product_key(row):
    return f'{row.groupId}:{row.id}:{row.saleGroup}'


def currency_key(kind, ident):
    return f'{kind}:{ident}'


def payment_award(bundle, kind, ident):
    """Actual currency awards, including refunds; never display duplicates."""
    return reward_items(bundle, kind, ident) + sum(
        item.reward_count for item in bundle.repaid_currency
        if (item.reward_type, item.reward_id) == (kind, ident))


def reserves(value, integer):
    if not isinstance(value, dict) or len(value) > 60:
        raise ValueError('货币预留必须为有效的货币与数量。')
    result = {}
    for key, count in value.items():
        if not isinstance(key, str) or re.fullmatch(r'[1-9][0-9]*:[0-9]+', key) is None:
            raise ValueError('货币预留标识无效。')
        kind, ident = map(int, key.split(':'))
        if (kind not in WALLET_FIELDS and kind not in (8, 19)) or (kind in WALLET_FIELDS and ident != 0):
            raise ValueError('暂不支持该类型的货币预留。')
        result[key] = integer(count, 0, 2**63-1)
    return result


def normalize_preferences(value, integer):
    if not isinstance(value, dict) or set(value) != {'wishlist', 'reserves'}:
        raise ValueError('商店设置需要心愿单和货币预留。')
    wishlist = value['wishlist']
    if not isinstance(wishlist, list) or len(wishlist) > 500:
        raise ValueError('心愿单最多保存 500 项。')
    if any(not isinstance(k, str) or re.fullmatch(r'[1-9][0-9]*:[1-9][0-9]*:[0-9]+', k) is None for k in wishlist) or len(set(wishlist)) != len(wishlist):
        raise ValueError('心愿单商品标识无效或重复。')
    return dict(wishlist=list(wishlist), reserves=reserves(value['reserves'], integer))


def normalize_purchase(value, integer):
    if not isinstance(value, dict) or set(value) != {'products', 'reserves'}:
        raise ValueError('兑换清单参数不完整。')
    if not isinstance(value['products'], list) or not 1 <= len(value['products']) <= 100:
        raise ValueError('请选择 1–100 项固定商品。')
    selected, seen = [], set()
    for item in value['products']:
        if not isinstance(item, dict) or set(item) != {'group_id', 'id', 'sale_group', 'count', 'expected'}:
            raise ValueError('兑换商品参数不完整。')
        row = {k: integer(item[k], 0 if k == 'sale_group' else 1, 100 if k == 'count' else 2**31-1)
               for k in ('group_id', 'id', 'sale_group', 'count')}
        key = row['group_id'], row['id'], row['sale_group']
        if key in seen or not isinstance(item['expected'], str) or re.fullmatch('[0-9a-f]{64}', item['expected']) is None:
            raise ValueError('商品重复或缺少当前价格／周期快照，请重新同步。')
        seen.add(key); row['expected'] = item['expected']; selected.append(row)
    return dict(products=selected, reserves=reserves(value['reserves'], integer))


def _reset(products, limit_type):
    field = {1: 'daily_reset_time', 2: 'weekly_reset_time', 3: 'monthly_reset_time'}.get(limit_type)
    return int(getattr(products, field)) if field else 0


def _fingerprint(row, bought, offer, reset):
    # Frozen price, exact sale identity, current count and period/window. A reset
    # or rotating offer cannot silently turn an old preview into a new purchase.
    data = [row.SerializeToString().hex(), bought, reset,
            [offer.start_time, offer.end_time, offer.end_delay_minutes, offer.event_index] if offer else None]
    return hashlib.sha256(json.dumps(data, separators=(',', ':')).encode()).hexdigest()


class ShopAdapter:
    def __init__(self, service):
        self.s = service
        self.catalog = service.catalog
        self.tables = service.tables

    def state(self):
        products = self.s.read('CashShopInfo')
        counts = self.s.read('CashShopPurchaseCountInfo')
        items = self.s.read('ItemInfo')
        now = self.s.read('ServerNowTime').server_time
        if now <= 0:
            raise ValueError('商店服务器时间未确认。')
        return products, counts, items, now

    def cards(self, products, counts, items, now, wallet=None):
        offers = {(r.group_id, r.id, r.sale_group): r for r in products.product_info}
        purchased = {(r.group_id, r.id, r.sale_group): r.count for r in counts.purchase_count_info}
        by_group = {}
        for r in self.tables.rows('CashProductTable').values():
            by_group.setdefault(r.groupId, []).append(r)
        result = []
        for shop in sorted(self.tables.rows('CashShopTable').values(), key=lambda r: (r.priority, r.id)):
            rows = []
            currencies = list(zip(shop.priceType, shop.priceId))
            name = '／'.join(self.catalog.item(t, i)['display_name'] for t, i in currencies)
            for r in sorted(by_group.get(shop.productGroupId, ()), key=lambda r: (r.priority, r.id, r.saleGroup)):
                key = r.groupId, r.id, r.saleGroup
                offer = offers.get(key)
                if r.timeLimitType > 0 and (offer is None or not offer.start_time <= now < offer.end_time + offer.end_delay_minutes * 60000):
                    continue
                # Server-bound event-index offers must remain in the event shop.
                if offer is not None and offer.event_index:
                    continue
                bought = purchased.get(key, 0)
                left = max(0, r.purchaseLimitCount-bought) if r.purchaseLimitType and r.purchaseLimitCount > 0 else None
                reset = _reset(products, r.purchaseLimitType)
                supported = (r.priceType in WALLET_FIELDS or r.priceType in (8, 19)) and r.purchaseLimitType in LIMIT_NAMES
                price_key = currency_key(r.priceType, r.priceId)
                stock = balance(items, r.priceType, r.priceId, now) if r.priceType in (8, 19) else (wallet or {}).get(price_key)
                valid_period = r.purchaseLimitType not in (1, 2, 3) or reset > now
                max_count = min(100 if r.bulkOrderAvailability else 1, left if left is not None else 100)
                # Wallet panel values are labelled snapshots. They do not set a
                # spendable limit; payment uses a fresh authoritative login.
                if r.priceType in (8, 19) and r.priceCount > 0:
                    max_count = min(max_count, stock // r.priceCount)
                reason = ('暂不支持现金或此支付类型' if not supported else '当前重置周期未确认，请重新同步' if not valid_period else
                          '本期限购已用完' if left == 0 else '可用道具不足' if max_count < 1 else '')
                rows.append(dict(product_key=product_key(r), group_id=r.groupId, id=r.id, sale_group=r.saleGroup,
                    name=self.catalog.text('LocalTextTable', r.productLocalTextId)[0] or f'商品 {r.id}',
                    reward=dict(type=9, id=r.randomboxId, name=self.catalog.lookup('box', r.randomboxId)['display_name']),
                    price=dict(type=r.priceType, id=r.priceId, count=r.priceCount, currency_key=price_key,
                               name=self.catalog.item(r.priceType, r.priceId)['display_name']),
                    stock=stock, stock_current=r.priceType in (8, 19), bought=bought, remaining=left,
                    limit_type=r.purchaseLimitType, limit_name=LIMIT_NAMES.get(r.purchaseLimitType, '未知限购'),
                    reset_time=str(reset), end_time=str(offer.end_time) if offer else None,
                    max_count=max_count, available=supported and valid_period and max_count > 0,
                    reason=reason, expected=_fingerprint(r, bought, offer, reset)))
            result.append(dict(id=shop.productGroupId, category=shop.groupId, tab=shop.id,
                name=name+'商店', products=rows, currencies=[dict(currency_key=currency_key(t, i), type=t, id=i,
                    name=self.catalog.item(t, i)['display_name'],
                    count=balance(items, t, i, now) if t in (8, 19) else (wallet or {}).get(currency_key(t, i)),
                    current=t in (8, 19)) for t, i in currencies]))
        return result

    def panel(self):
        values = self.state()
        wallet = getattr(self.s.api.client, 'managed_wallet_snapshot', {})
        return dict(feature='shops', queried_at=datetime.now().astimezone().isoformat(),
            server_time=str(values[3]), shops=self.cards(*values, wallet=wallet),
            wallet_note='钱包金额为最近登录快照；确认兑换时刷新真实余额并核对预留。道具数量来自当前库存。',
            facts={n:self.s.facts[n] for n in ('CashShopInfo','CashShopPurchaseCountInfo','ItemInfo','ServerNowTime')})

    def _selected(self, values, selected):
        all_cards = {(r['group_id'], r['id'], r['sale_group']): r for shop in self.cards(*values) for r in shop['products']}
        result = []
        for item in selected:
            card = all_cards.get((item['group_id'], item['id'], item['sale_group']))
            if card is None or card['expected'] != item['expected']:
                raise ValueError('所选商品的价格、销售期、购买次数或重置周期已变化，请同步后重新预览。')
            if not card['available'] or item['count'] > card['max_count']:
                raise ValueError((card['reason'] if card else '') or '兑换数量超出当前限购或可用道具。')
            result.append((item, card))
        return result

    def buy(self, value):
        initial = self.state()
        selected = self._selected(initial, value['products'])
        required = {}
        for item, card in selected:
            key = card['price']['currency_key']
            required[key] = required.get(key, 0) + card['price']['count']*item['count']
        refresh = getattr(self.s.api.client, 'managed_refresh_wallet', None)
        if any(int(key.split(':')[0]) in WALLET_FIELDS for key in required) and not callable(refresh):
            raise ValueError('当前会话缺少商店真实钱包核对入口。')
        wallet = wallet_values(refresh('shop_precheck')) if callable(refresh) and any(int(k.split(':')[0]) in WALLET_FIELDS for k in required) else {}
        # The refresh can change the session and cross a reset. Recheck the full
        # frozen selection before any purchase and reject a changed period.
        if wallet:
            initial = self.state(); selected = self._selected(initial, value['products'])
        for key, cost in required.items():
            kind, ident = map(int, key.split(':'))
            stock = balance(initial[2], kind, ident, initial[3]) if kind in (8, 19) else wallet.get(key)
            if stock is None or stock-cost < value['reserves'].get(key, 0):
                raise ValueError('兑换总费用超出当前余额或会动用所设预留；未发送兑换。')
        directory = getattr(self.s.api.client, 'directory', None)
        context = getattr(self.s.api.client, 'state_context', {})
        if not isinstance(context, dict) or not context.get('account') or not context.get('data_version'):
            raise ValueError('当前商店账号或数据版本未确认，未发送兑换。')
        journal = dict(schema=2, account=context['account'], data_version=context['data_version'],
                       parameters=value, completed=[], current=None)

        def save():
            if isinstance(directory, (str, Path)):
                destination = Path(directory)/'shop-purchases.private.json'
                temporary = destination.with_suffix('.tmp')
                temporary.write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding='utf-8')
                replace_file(temporary, destination)

        save(); results = []
        for index, (item, _) in enumerate(selected):
            if self.s.stopped():
                return dict(results=results, stopped=True, completed=len(results), remaining=len(selected)-len(results))
            current = self.state()
            _, card = self._selected(current, [item])[0]
            price = card['price']; kind, ident = price['type'], price['id']; cost = price['count']*item['count']
            if kind in (8, 19):
                before = balance(current[2], kind, ident, current[3])
                selection = payment(current[2], kind, ident, cost, current[3]) if cost else []
            else:
                before = wallet_values(refresh('shop_item_precheck'))[price['currency_key']]
                current = self.state(); _, card = self._selected(current, [item])[0]
                selection = [pb.ItemDBInfo(type=kind, item_id=ident, item_count=cost)] if cost else []
            if before-cost < value['reserves'].get(price['currency_key'], 0):
                raise ValueError('当前余额已变化，本商品会动用货币预留，已停止后续兑换。')
            award_types = potential_types(self.tables, card['reward']['id'])
            inventory_before = reward_snapshot(self.s, refresh, award_types, 'shop_reward_precheck')
            # The full award snapshot also refreshes the session. Confirm the
            # frozen sale identity once more before issuing the single send.
            current = self.state(); _, card = self._selected(current, [item])[0]
            actual_balance = (balance(current[2],kind,ident,current[3]) if kind in (8,19)
                              else inventory_before['wallet'][price['currency_key']])
            if actual_balance != before:
                raise ValueError('完整库存前查期间支付余额变化，请刷新后重新预览。')
            record = dict(item=item, card=card, before=before, cost=cost,
                          reserve=value['reserves'].get(price['currency_key'], 0), status='sending',
                          reward_inventory=inventory_before)
            journal['current'] = record; save()
            self.s.progress(index, len(selected), f'兑换 {card["name"]}', 'running')
            response = self.s.mutation('CashShopBuy', group_id=item['group_id'], event_schedule_id=0,
                buy_info=[dict(product_id=item['id'], sale_group=item['sale_group'], buy_count=item['count'])],
                use_item_info=selection, env_info=dict(is_live=True, use_sdk=False),
                billing_info=dict(pay_id=str(item['id']), purchase_receipt=str(item['id']), price_info=dict(price_currency_code='NONE', price=0)))
            record.update(status='received', gained=payment_award(response.reward_info_bundle, kind, ident), response=response.SerializeToString().hex()); save()
            result = self.check_received(record, refresh)
            results.append(dict(name=card['name'], count=item['count'], **result))
            journal['completed'].append(record); journal['current'] = None; save()
            self.s.verified('shop_buy_item', result, ['exact_purchase_count', 'exact_selected_currency_delta', 'reserve_preserved', 'complete_award_inventory_delta'])
        return self.s.verified('shop_buy', dict(results=results, completed=len(results), remaining=0),
            ['fixed_selection_completed', 'each_purchase_verified', 'currency_reserves_preserved'])

    def check_received(self, record, refresh):
        item, card = record['item'], record['card']; kind, ident = card['price']['type'], card['price']['id']
        receipt = pb.CashShopBuyResponse.FromString(bytes.fromhex(record['response']))
        checked(receipt.HasField('reward_info_bundle'), 'Shop reward receipt')
        now = self.s.read('ServerNowTime').server_time
        checked(now > 0 and (not int(card['reset_time']) or now < int(card['reset_time'])), 'Shop same purchase period')
        counts = self.s.read('CashShopPurchaseCountInfo')
        count = next((r.count for r in counts.purchase_count_info if (r.group_id, r.id, r.sale_group) ==
                      (item['group_id'], item['id'], item['sale_group'])), 0)
        checked(count == card['bought']+item['count'], 'Shop purchase count')
        if kind in (8, 19):
            after = balance(self.s.read('ItemInfo'), kind, ident, now)
        else:
            after = wallet_values(refresh('shop_postcheck'))[card['price']['currency_key']]
            self.s.read('ItemInfo')
        checked(after == record['before']-record['cost']+record['gained'], 'Shop payment balance')
        checked(after >= record.get('reserve', 0), 'Shop reserve postcheck')
        inventory_audit = None
        if 'reward_inventory' in record:
            inventory_after = reward_snapshot(self.s, refresh, record['reward_inventory']['kinds'], 'shop_reward_postcheck')
            inventory_audit = verify_reward_inventory(record['reward_inventory'], inventory_after,
                receipt.reward_info_bundle, card['price']['currency_key'], record['cost'])
        record.update(status='verified', after=after)
        return dict(cost=record['cost'], remaining_balance=after, bought=count,
                    response=self.s.export(receipt), inventory_audit=inventory_audit,
                    legacy_inventory_snapshot_missing=inventory_audit is None)


def reconcile_shop(service, case):
    path = Path(case.get('evidence', ''))/'shop-purchases.private.json'
    if not path.is_file():
        raise ValueError('没有本次商店兑换检查点，不能自动核对。')
    journal = json.loads(path.read_text(encoding='utf-8'))
    context = getattr(service.api.client, 'state_context', {})
    if (not isinstance(context, dict) or not context.get('account') or not context.get('data_version') or
            any(journal.get(k) != context.get(k) or case.get(k) != context.get(k) for k in ('account','data_version'))):
        raise ValueError('商店原账号或数据版本尚未确认，继续保留原兑换记录。')
    if journal.get('parameters') != case.get('parameters'):
        raise ValueError('商店兑换记录与原固定清单不一致。')
    record = journal.get('current')
    if record is None:
        return dict(resolved=True, completed=len(journal['completed']), remaining=len(journal['parameters']['products'])-len(journal['completed']))
    if record.get('status') not in ('received', 'verified'):
        raise ValueError('原兑换响应尚未确认，保留原记录；不会重新发送兑换。')
    refresh = getattr(service.api.client, 'managed_refresh_wallet', None)
    if record['card']['price']['type'] in WALLET_FIELDS and not callable(refresh):
        raise ValueError('缺少真实钱包核对入口。')
    result = ShopAdapter(service).check_received(record, refresh)
    journal['completed'].append(record); journal['current'] = None
    temporary = path.with_suffix('.tmp'); temporary.write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding='utf-8'); replace_file(temporary, path)
    return dict(resolved=True, result=result, completed=len(journal['completed']),
                remaining=len(journal['parameters']['products'])-len(journal['completed']), mutation_requests_sent=0)
