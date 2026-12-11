"""Small, serializable business decisions shared by panels and execution."""
from datetime import datetime, timezone


STATUSES = {'available', 'unavailable', 'missing_state', 'unsupported', 'reconciliation_required'}


def decision(status, reason='', *, missing=(), cost=(), context=None, recovery_action=None, **details):
    if status not in STATUSES:
        raise ValueError('Unknown business decision status')
    result = dict(status=status, available=status == 'available', reason=reason,
                  missing_state=list(missing), expected_cost=list(cost),
                  freshness=dict(context or {}), recovery_action=recovery_action)
    result.update(details)
    return result


def observation(*, source, observed_at=None, account=None, data_version=None,
                server_time=None, validity='valid'):
    return dict(account=account, data_version=data_version, source=source,
                observed_at=observed_at or datetime.now(timezone.utc).isoformat(),
                server_time=str(server_time) if server_time is not None else None,
                validity=validity)
