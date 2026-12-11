"""Provenance-aware wallet facts; never acquires a session or queries the game.

The current client has no independently audited read-only full-wallet response.
Login observations therefore remain snapshots. A future authoritative reader
must supply account/version/time and invalidate its observation after a wallet
mutation; changing a boolean on a login snapshot is not a refresh operation.
"""
from assistant_state import decision


WALLET_FIELDS = {
    12: 'catalyst', 23: 'bonus_hunting_ap', 24: 'pvp_ticket_stack',
    33: 'torch_light_ap', 42: 'dating_ap_stack', 72: 'friendship_ap_stack',
}
AUTHORITATIVE_SOURCES = {
    'LoginUser.user_info', 'JoinUser.user_info', 'PlatformLogin.user_info',
    'BattleGiveUp.user_info',
}
MAX_PAYMENT_AGE_MS = 15_000


def login_wallet_snapshot(user, observed_at, *, account=None, data_version=None):
    """Whitelist currency values; UserDBInfo credentials can never be exported."""
    return dict(
        observed_at=observed_at, account=account, data_version=data_version,
        source='LoginUser.user_info', validity='snapshot', server_time=None,
        balances={str(kind): int(getattr(user, field))
                  for kind, field in WALLET_FIELDS.items() if hasattr(user, field)},
    )


def wallet_cost_gate(wallet, kind, amount, *, context=None):
    """Decide a wallet cost without confusing a missing balance with zero.

Only an authoritative observation explicitly valid for the same account/data
version and current server clock can authorize payment. The login helper above
never creates such an observation; restored/cache/projected balances cannot
be promoted here. This function is internal, not a user-supplied payment flag.
"""
    if type(kind) is not int or type(amount) is not int or amount < 0:
        raise ValueError('Wallet cost requires an integer type and nonnegative amount')
    context = dict(context or {})
    cost = [dict(type=kind, count=amount, payment_order=1)] if amount else []
    if amount == 0:
        return decision('available', cost=cost, context=context)
    wallet = wallet if isinstance(wallet, dict) else {}
    balances = wallet.get('balances')
    value = balances.get(str(kind)) if isinstance(balances, dict) else None
    provenance = {key: wallet.get(key) for key in
                  ('source', 'observed_at', 'account', 'data_version', 'server_time', 'validity')}
    missing = [f'wallet.{kind}.current_balance']
    details = dict(balance=value if type(value) is int and value >= 0 else None,
                   balance_current=False, balance_source=provenance)
    known = type(value) is int and value >= 0
    if not known:
        return decision('missing_state', '缺少当前催化剂余额。' if kind == 12 else '缺少当前钱包余额。',
                        missing=missing, cost=cost, context=context, **details)
    same_identity = (context.get('account') is not None and context.get('data_version') is not None
                     and wallet.get('account') == context['account']
                     and wallet.get('data_version') == context['data_version'])
    observed_time, now = wallet.get('server_time'), context.get('server_time')
    try:
        if type(observed_time) is bool or type(now) is bool:
            raise ValueError('Boolean server time is not an observation')
        observed_time, now = int(observed_time), int(now)
        timely = observed_time > 0 and 0 <= now-observed_time <= MAX_PAYMENT_AGE_MS
    except (TypeError, ValueError, OverflowError):
        timely = False
    if not (same_identity and timely and wallet.get('validity') == 'valid'
            and wallet.get('source') in AUTHORITATIVE_SOURCES and wallet.get('observed_at')):
        return decision('missing_state',
                        '已有余额仅为快照或缺少有效来源，不能据此授权扣费。',
                        missing=missing, cost=cost, context=context, **details)
    details['balance_current'] = True
    if value < amount:
        return decision('unavailable', f'当前余额 {value}，本次需要 {amount}。',
                        cost=cost, context=context, **details)
    return decision('available', cost=cost, context=context, **details)
