"""Original schedule initialization at fresh gameplay entry boundaries.

ScheduleInitialize 0601A9D9 and the daily reset callback 0601A970 send the
0601A913 list as one request.  A later one-resource refresh is not equivalent:
the server can retain a different resource's pre-reset recovery clock.
Never call this from an active battle or a replay/reconciliation path.
"""
import protos_pb2 as pb
from arena_rules import arena_idle


SOURCE_CHARGE_TYPES = (15, 21, 30, 32, 35, 41, 55, 71)


def source_charge_state(value):
    """Retain the actual returned clocks; an omitted type is not zero.

    The request's eight types are not a promise that locked resources have a
    response row.  Initial callback 1A96F/1A97A accepts every returned type,
    reinitializing an existing key (last row wins).  Keep that exact state;
    payment gates independently require their own applicable resource.
    """
    from game_workflows import WorkflowPrecondition
    if not isinstance(value, pb.ChargeCostInfoResponse):
        raise WorkflowPrecondition('新战斗缺少有效的原客户端资源恢复时钟，未进入战斗。')
    rows = list(value.cost_time_info)
    # These structural/nonnegative checks are local data integrity checks,
    # not claims that the source callback requires eight unique response rows.
    if any(not row.HasField('cost_item_info') or row.cost_item_info.item_count < 0
           or row.last_charge_time < 0 for row in rows):
        raise WorkflowPrecondition('新战斗资源恢复时钟包含无效值，未进入战斗。')
    return {row.cost_item_info.type: (row.cost_item_info.item_count, row.last_charge_time)
            for row in rows}


def initialize_battle_charge_costs(read, *, idle_state=None):
    """Initialize once before snapshots/budgets for a fresh battle entry.

    An already observed idle state may be passed by the immediate caller to
    preserve its original idle error contract and avoid a redundant query. It
    must precede any wallet login, pack selection, matching or battle mutation.
    """
    from game_workflows import WorkflowPrecondition
    idle = read('BattleVerifyState') if idle_state is None else idle_state
    if not arena_idle(idle):
        raise WorkflowPrecondition('仍有其他进行中的原战斗，未初始化新战斗的资源恢复时钟。')
    value = read('ChargeCostInfo', element_type=list(SOURCE_CHARGE_TYPES))
    source_charge_state(value)
    return value
