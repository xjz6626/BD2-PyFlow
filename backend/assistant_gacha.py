"""Current draw metadata, history and known transaction responses."""
from google.protobuf.json_format import MessageToDict
import hashlib


def gacha_details(catalog, pools, history):
    rates = catalog.tables.rows('GachaRateDisplayTable').values()
    for pool in pools:
        pool['rates'] = [dict(id=r.id, group_id=r.groupId, type=r.type,
            name=catalog.text('LocalTextTable', r.nameLocalText)[0] or f'概率项 {r.id}',
            rate=r.displayRate, description=catalog.text('LocalTextTable', r.gachaRateText)[0] if r.gachaRateText else '')
            for r in rates if r.gachaGroupId == pool['group_id']]
        pool['rate_source'] = '当前客户端 GachaRateDisplayTable（普通抽取公示概率；保底和指定规则另计）'
    rows = []
    for row in history.gacha_log:
        rows.append(dict(record_key=hashlib.sha256(row.SerializeToString(deterministic=True)).hexdigest(),
            group_id=row.gacha_group_id,
            pool=catalog.lookup('gacha_group', row.gacha_group_id)['display_name'],
            count=row.gacha_count, time=str(row.log_time), buy_type=row.buy_type,
            gacha_type=row.gacha_type, pickup_id=row.pickup_item_id,
            rewards=catalog.annotate(row.reward_info_bundle),
            pity=[MessageToDict(v, preserving_proto_field_name=True) for v in row.gacha_fixed_info]))
    labels={'char5_pick_up_costume':'★5 当期服装','char5_costume':'★5 其他服装','char4_costume':'★4 服装','char3_costume':'★3 服装',
            'char5_pick_up_equip4':'★5 当期 UR 装备','char5_equip4':'★5 其他 UR 装备','char5_equip3':'★5 SR 装备',
            'char4_equip4':'★4 UR 装备','char4_equip3':'★4 SR 装备','char4_equip2':'★4 R 装备',
            'char3_equip4':'★3 UR 装备','char3_equip3':'★3 SR 装备','char3_equip2':'★3 R 装备'}
    statistics=[]
    for total in history.gacha_total_count_info:
        counts=[dict(key=f.name,name=labels.get(f.name,f.name),count=getattr(total,f.name))
                for f in total.DESCRIPTOR.fields if f.name!='gacha_log_type']
        count=sum(r['count'] for r in counts)
        statistics.append(dict(type=total.gacha_log_type,name=['服装 Pick Up','普通服装','装备 Pick Up','普通装备'][total.gacha_log_type]
            if 0<=total.gacha_log_type<=3 else f'历史类型 {total.gacha_log_type}',total=count,
            counts=[dict(r,rate=r['count']/count if count else None) for r in counts if r['count']>0]))
    return dict(rows=rows, next_cursor=str(min((r.log_time for r in history.gacha_log), default=0)), statistics=statistics,
                has_more=bool(rows), totals=catalog.annotate(history).get('gacha_total_count_info', []),
            source='服务器 GachaLog；仅包含服务器保留的历史记录')


def gacha_transaction_busy(transport):
    """Recognize the observed pre-transaction lock rejection only."""
    return (transport.get('path') == '/GachaBuy' and transport.get('attempt_count') == 1
            and transport.get('http_status') == 200 and transport.get('error_type') == -6
            and transport.get('packet_code') == 146 and transport.get('empty_error_payload') is True
            and transport.get('error_message') == '[GachaBuy] redisSetNx ERROR TRANSACTION')


def checked_free_gacha_rejection(row):
    return (row.get('path') == '/GachaBuy' and row.get('status') == 'returned' and row.get('decoded') is False
            and row.get('free_gacha_rejection_checked') is True and gacha_transaction_busy(row.get('transport') or {}))
