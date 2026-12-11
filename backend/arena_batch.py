"""Bounded arena batch planning and isolated per-match journal scopes.

One match owns one immutable end/exit claim and one resumable ledger.  The
transport/session remain shared so switching a journal never creates a second
login, repeats a sequence number, or retries a mutation.
"""
from contextlib import contextmanager
import json
from pathlib import Path
from arena_rules import arena_eligibility, arena_boost_max, _field, _tickets


def arena_options(responses, tables=None, wallet=None, *, persistent_balance=None,
                  persistent_balance_current=False, refresh_available=False):
    """Expose preview balances separately from authority to spend them."""
    if persistent_balance is None and isinstance(wallet, dict):
        balances = wallet.get('balances', {})
        candidate = balances.get('24') if isinstance(balances, dict) else None
        if type(candidate) is int and candidate >= 0:
            persistent_balance = candidate
    eligible = arena_eligibility(responses, max_tickets=arena_boost_max(tables))
    return dict(max_multiplier=arena_boost_max(tables),
                available_free_tickets=_tickets(responses.get('ChargeCostInfo')),
                available_persistent_tickets=persistent_balance,
                persistent_balance_current=persistent_balance_current,
                persistent_balance_source=('LoginUser 当前服务器响应' if persistent_balance_current
                    else ('登录钱包快照 · ' + str(wallet.get('observed_at', ''))
                          if isinstance(wallet, dict) and persistent_balance is not None else '尚未取得登录钱包余额')),
                persistent_refresh_available=refresh_available,
                match_conditions_available=eligible['match_conditions_available'])


def arena_plan(responses, tickets=1, persistent_tickets=0, *, tables=None,
               persistent_balance=None, persistent_balance_current=False, context=None):
    """Client parity: a fixed boost, floor(total / boost), and unspent remainder.

    Selecting persistent tickets is a maximum budget, never a request to buy
    tickets.  The plan is frozen at start so replenishment cannot extend a run.
    """
    eligibility = arena_eligibility(responses, tickets, context,
        persistent_tickets=persistent_tickets, persistent_balance=persistent_balance,
        persistent_balance_current=persistent_balance_current, max_tickets=arena_boost_max(tables))
    free = _tickets(responses.get('ChargeCostInfo'))
    authorized = 0
    if type(persistent_tickets) is int and persistent_tickets > 0:
        if persistent_balance_current and type(persistent_balance) is int and persistent_balance >= 0:
            authorized = min(persistent_tickets, persistent_balance)
        else:
            eligibility.update(status='missing_state', available=False,
                reason='一键挑战使用持久券前需要重新登录取得当前余额。',
                missing_state=['LoginUser.user_info.pvp_ticket_stack'])
    total = (free if type(free) is int and free >= 0 else 0) + authorized
    count = total // tickets if type(tickets) is int and tickets > 0 else 0
    consumed = count * tickets if type(tickets) is int and tickets > 0 else 0
    free_used = min(free, consumed) if type(free) is int and free >= 0 else 0
    result = dict(eligibility, multiplier=tickets, available_free_tickets=free,
                  available_persistent_tickets=persistent_balance,
                  persistent_ticket_budget=persistent_tickets,
                  authorized_persistent_tickets=authorized,
                  free_tickets_to_use=free_used,
                  persistent_tickets_to_use=consumed-free_used,
                  total_tickets=total, tickets_to_use=consumed,
                  battle_count=count, remainder=total-consumed,
                  multipliers=[tickets] * count)
    if count == 0 and result['available']:
        result.update(status='unavailable', available=False, reason='所选倍率下的授权门票不足一场。')
    return result


def write_batch_manifest(directory, value):
    """Atomically publish progress; the private match ledgers stay authoritative."""
    if not isinstance(directory, (str, Path)):
        return
    path = Path(directory) / 'arena-batch.private.json'
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


@contextmanager
def arena_match_scope(api, index, *, prefix='arena-match', directory_root=None):
    """Keep each match recoverable while preserving the original live client.

    RelationshipJournalClient's hooks resolve these attributes dynamically.
    Keeping the client object itself also preserves observation callbacks,
    connection pooling, session state, and durable sequence allocation.
    """
    client = api.client
    root = directory_root if directory_root is not None else getattr(client, 'directory', None)
    if not isinstance(root, (str, Path)):
        yield None
        return
    if type(index) is not int or index < 1:
        raise ValueError('Arena match index must be positive')
    if prefix not in ('arena-match', 'event-battle', 'event-mini', 'exploration-battle', 'pack-story-battle'):
        raise ValueError('Unsupported isolated journal prefix')
    directory = Path(root) / f'{prefix}-{index:04d}'
    directory.mkdir(parents=False, exist_ok=False)
    missing = object()
    names = ('directory', 'ledger', 'rows', 'verified', 'reward_responses')
    original = {name: getattr(client, name, missing) for name in names}
    client.directory = directory
    client.ledger = directory / 'ledger.private.json'
    client.rows = []
    client.verified = []
    client.reward_responses = []
    try:
        yield directory
    finally:
        # Reward presentation is allowed to include all independently confirmed
        # matches, while the durable child journal contains only its own match.
        rewards = client.reward_responses
        rows = client.rows
        verified = client.verified
        for name, value in original.items():
            if value is missing:
                delattr(client, name)
            else:
                setattr(client, name, value)
        if isinstance(original['reward_responses'], list):
            original['reward_responses'].extend(rewards)
        if isinstance(original['verified'], list):
            original['verified'].extend(dict(event, **{('arena_match_index' if prefix=='arena-match' else 'event_action_index'):index}) for event in verified)
        if isinstance(original['rows'], list):
            for row in rows:
                copied = dict(row, **{('arena_match_index' if prefix=='arena-match' else 'event_action_index'):index})
                if isinstance(copied.get('prefix'), str):
                    copied['prefix'] = directory.name + '/' + copied['prefix']
                original['rows'].append(copied)
            save = getattr(client, 'save', None)
            if callable(save):
                save()
