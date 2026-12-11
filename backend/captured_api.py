"""Typed bindings for captured and separately source-reversed routes.

Each module method builds a real request, validates its shape, sends it with the
correct wire policy and parses its concrete response. No captured IDs or results
are defaults. build() and parse_response() also support fully offline use.
"""
import base64
import inspect
import json
from dataclasses import dataclass
from pathlib import Path
from google.protobuf.message import Message
from google.protobuf.json_format import ParseDict, MessageToDict
import protos_pb2 as pb
from api_client import APIClient
from capture_audit import wire_issues

MANIFEST = json.loads(Path(__file__).with_name('captured_routes.json').read_text(encoding='utf-8'))
SOURCE_MANIFEST = json.loads(Path(__file__).with_name('relationship_routes.json').read_text(encoding='utf-8'))
ARCHIVE_MANIFEST = json.loads(Path(__file__).with_name('archived_routes.json').read_text(encoding='utf-8'))
EVENT_MANIFEST = json.loads(Path(__file__).with_name('event_routes.json').read_text(encoding='utf-8'))
ROUTINE_MANIFEST = json.loads(Path(__file__).with_name('routine_routes.json').read_text(encoding='utf-8'))
TODO_MANIFEST = json.loads(Path(__file__).with_name('todo_routes.json').read_text(encoding='utf-8'))
FISH_MANIFEST = json.loads(Path(__file__).with_name('fish_routes.json').read_text(encoding='utf-8'))
ALL_ROUTES = MANIFEST['routes'] + SOURCE_MANIFEST['routes'] + ARCHIVE_MANIFEST['routes'] + EVENT_MANIFEST['routes'] + ROUTINE_MANIFEST['routes'] + TODO_MANIFEST['routes'] + FISH_MANIFEST['routes']
ROUTES = {route['name']: route for route in ALL_ROUTES}
if len(ROUTES) != len(ALL_ROUTES):
    raise ValueError('Source-reversed routes must not replace captured contracts')
BY_PATH = {route['path']: route for route in ALL_ROUTES}
ALIASES = {
    'ItemDBInfo': {'inven_index': 'item_unique_id', 'id': 'item_id', 'count': 'item_count'},
    'RewardDBInfo': {'id': 'reward_id', 'type': 'reward_type', 'count': 'reward_count'},
    'GachaScheduleDBInfo': {'group_id': 'id', 'start_time': 'start_date', 'end_time': 'end_date'},
    'PlatformLoginResponse': {'user_info': 'user_db_info'},
    'EventMissionInfoResponse': {'mission_info': 'event_mission_info'},
}


class ProtocolMismatch(ValueError):
    pass


def _json_value(value, descriptor):
    if isinstance(value, Message):
        value = MessageToDict(value, preserving_proto_field_name=True)
    if not isinstance(value, dict):
        raise TypeError('Expected message fields for ' + descriptor.name)
    normalized = {}
    aliases = ALIASES.get(descriptor.name, {})
    for key, item in value.items():
        key = aliases.get(key, key)
        if key not in descriptor.fields_by_name:
            raise ValueError('Unknown field ' + descriptor.name + '.' + key)
        if key in normalized:
            raise ValueError('Duplicate field alias ' + key)
        field = descriptor.fields_by_name[key]
        if item is None:
            normalized[key] = None
            continue
        if field.message_type:
            if field.message_type.GetOptions().map_entry:
                nested = field.message_type.fields_by_name['value']
                item = {str(k): _json_value(v, nested.message_type) if nested.message_type else v for k, v in item.items()}
            elif field.is_repeated:
                item = [_json_value(v, field.message_type) for v in item]
            else:
                item = _json_value(item, field.message_type)
        elif field.type == field.TYPE_BYTES:
            item = ([base64.b64encode(v).decode('ascii') if isinstance(v, bytes) else v for v in item]
                    if field.is_repeated else base64.b64encode(item).decode('ascii') if isinstance(item, bytes) else item)
        normalized[key] = item
    return normalized


def _positive(values, label):
    values = list(values)
    if not values or any(type(value) is not int or value <= 0 for value in values) or len(set(values)) != len(values):
        raise ValueError(label + ' requires unique positive inventory indices')


def validate_request(name, request):
    issues = wire_issues(request.SerializeToString(), request.DESCRIPTOR)
    if name=='EquipOptionReRoll' and (request.equip_inven_index<=0 or len(request.main_opt_lock)>2 or
            len(request.sub_opt_lock)>3 or request.reroll_type not in (0,1) or not request.consume_item or
            any(i.item_count<=0 or i.type not in (4,8) for i in request.consume_item)):
        raise ValueError('Attribute refinement requires owned equipment, current lock arrays and explicit positive payment')
    if name=='EquipOptionReRollConfirm' and request.equip_inven_index<=0:
        raise ValueError('Attribute refinement confirmation requires a current equipment candidate')
    if name=='MyRoomLike' and request.target_owner_index<=0:
        raise ValueError('MyRoomLike requires a current recommended player')
    if name == 'QuickBattle' and (request.battle_mode != 17 or
            min(request.battle_index, request.stage_magic_group_id, request.stage_magic_id) <= 0 or
            not 1 <= request.battle_count <= 100):
        raise ValueError('Event sweep requires mode 17, a current stage/deck and 1–100 runs')
    if name in ('MiniPuzzleInfo','MiniGameBingoInfo','MiniGameRouletteInfo'):
        _positive(request.event_schedule_id,'Current minigame schedule selection')
    if name in ('PackEventStoryClear','EventReward'):
        fields=('event_uid','group_id','id') if name=='PackEventStoryClear' else ('event_schedule_id','reward_group_id','reward_id')
        if any(getattr(request,f)<=0 for f in fields):
            raise ValueError('Current positive event and content identifiers are required')
    if name in ('MiniPuzzleOpen','MiniPuzzleAllOpen','MiniGameBingoPlay'):
        if request.event_schedule_id<=0 or not request.consume_item or any(i.item_count<=0 for i in request.consume_item):
            raise ValueError('Current schedule and positive explicit minigame payment are required')
        if name=='MiniPuzzleOpen' and request.puzzle_reward_id<=0:
            raise ValueError('A current unopened puzzle reward is required')
        if name=='MiniGameBingoPlay' and request.play_count<=0:
            raise ValueError('An explicit positive play count is required')
    if issues:
        raise ProtocolMismatch(str(issues))
    if name in ('MailOpen', 'EquipBreak'):
        _positive(request.inven_index, name)
    if name == 'EquipBreak' and len(request.inven_index) > 100:
        raise ValueError('Use EquipmentFlow to split dismantling into client batches of 100')
    if name == 'EquipSequenceUpgrade' and (request.inven_index <= 0 or not 1 <= request.upgrade_count <= 100
            or not 1 <= request.upgrade_target_level <= 9 or request.upgrade_seq or request.upgrade_gold_limit):
        raise ValueError('Sequential equipment upgrades require a current item and bounded individual upgrade mode')
    if name == 'HuntDispatch' and min(request.hunt_dispatch_group_id, request.hunt_dispatch_id, request.count) <= 0:
        raise ValueError('HuntDispatch requires explicit valid group, hunt and count')
    if name == 'GachaBuy' and (request.id <= 0 or request.buy_type not in (0, 1, 2, 3)):
        raise ValueError('GachaBuy requires a current product and a known buy_type')
    if name == 'GachaBuy' and request.buy_type == 0 and request.use_gacha_ticket_info:
        raise ValueError('Free draws must not include ticket selection')
    if name == 'EquipSequenceSmelting' and (request.inven_index <= 0 or request.smelting_count <= 0):
        raise ValueError('Smelting requires explicit owned equipment and attempt count')
    if name == 'EquipUpgradeToBreakAuto':
        _positive(request.equip_inven_index, name)
        if request.upgrade_target_level <= 0:
            raise ValueError('An explicit target level is required')
    if name == 'EquipBatchUse' and not request.equip_batch_info:
        raise ValueError('An explicit equipment change list is required')
    if name == 'CharGrowth' and (request.inven_index <= 0 or not request.item_info):
        raise ValueError('CharGrowth requires a current owned character and explicit material selection')
    if name == 'CharSpecialScoutBuy' and request.id <= 0:
        raise ValueError('A current scout character ID is required')
    if name == 'CostumeNodeActivation':
        if min(request.char_inven_index, request.costume_inven_index) <= 0:
            raise ValueError('Current owned character and costume indices are required')
        _positive(request.id, 'Costume node selection')
    if name == 'MiniGameRouletteDraw' and min(request.event_schedule_id, request.draw_count) <= 0:
        raise ValueError('A current event schedule and explicit draw count are required')
    if name == 'MiniGameRouletteInfo':
        _positive(request.event_schedule_id, 'Roulette event schedule selection')
    if name in ('DatingMessageUpdate', 'DatingEpisodeClear', 'DatingMessageReward',
                'FriendshipSpecialEpisodeClear') and min(request.group_id, request.id) <= 0:
        raise ValueError('Current dating group/message or episode IDs are required')
    if name == 'DatingMessageUpdate' and request.select_text_id < 0:
        raise ValueError('A dialogue choice must be zero or an actual text ID')
    if name == 'FriendshipCounseling' and (min(request.costume_id, request.session_id) <= 0 or request.select_index < 0):
        raise ValueError('Current costume/session and a nonnegative choice index are required')
    if name == 'FriendshipGift':
        if request.costume_id <= 0 or not request.item_info:
            raise ValueError('Gift requires a current costume and explicit materials')
        if any(i.item_id <= 0 or i.item_count <= 0 or i.item_unique_id < 0 for i in request.item_info):
            raise ValueError('Gift materials require positive IDs/counts and valid indices')
    if name == 'DatingApBuy' and (request.buy_count <= 0 or not request.HasField('use_item_info')
                                or request.use_item_info.type <= 0 or request.use_item_info.item_count <= 0):
        raise ValueError('Explicit purchase count and table-backed payment are required')
    if name == 'CharPartnerReward' and min(request.inven_index, request.reward_step) <= 0:
        raise ValueError('Current character and next reward step are required')
    if name == 'CharHealing':
        _positive(request.char_inven, name)
        if request.inven_index <= 0 or request.inven_index in request.char_inven or request.food_index:
            raise ValueError('Character revival requires an owned caster and explicit recipients')
    if name == 'CharPartnerStoryReward' and (min(request.inven_index, request.partner_char_index) <= 0
                                           or request.inven_index == request.partner_char_index):
        raise ValueError('Two different owned characters are required')
    if name in ('AlchemyBatch','EquipMaking'):
        identifier = request.alchemy_id if name=='AlchemyBatch' else request.making_id
        count = request.alchemy_count if name=='AlchemyBatch' else request.making_count
        if min(request.inven_index,identifier,count)<=0 or not request.item_info:
            raise ValueError('Current owned talent character, recipe, count and explicit materials are required')
        if any(i.type<=0 or i.item_count<=0 or i.item_unique_id<0 for i in request.item_info):
            raise ValueError('Crafting materials require explicit valid types, indices and positive counts')
    if name=='MiniGameBingoInfo':
        _positive(request.event_schedule_id,'Current bingo event schedule selection')
    if name=='TalentSkillUse' and (request.inven_index<=0 or request.food_index<0 or any(i<=0 for i in request.object_id)):
        raise ValueError('Current owned talent character and valid optional object/food indices are required')
    if name=='TimePause' and request.action_type not in (0,1):
        raise ValueError('Only the captured client pause action types 0 and 1 are supported')
    if name == 'LoginUser' and not request.access_token:
        raise ValueError('LoginUser requires an access token')
    if name in ('UseRandomBox','UseResourceItem') and (request.inven_index <= 0 or not 1 <= request.use_count <= 100):
        raise ValueError('Item use requires an owned stack and explicit count')
    if name == 'MiniGameBoardInfo':
        _positive(request.event_schedule_id, 'Current board schedule selection')
    if name == 'MiniGameBoardPlay' and (request.event_schedule_id <= 0 or not request.consume_item or
                                        any(i.item_unique_id <= 0 or i.item_count <= 0 for i in request.consume_item)):
        raise ValueError('Board play requires a current event and explicit token payment')
    if name == 'FishingShopSell':
        _positive((r.inven_index for r in request.sell_item_info), 'Selected fish')
        if len(request.sell_item_info)>100 or any(min(r.group_id,r.id)<=0 or r.sell_count!=1 for r in request.sell_item_info):
            raise ValueError('Sell only selected owned fish in a bounded batch')
    if name == 'FishingShopBuy' and (min(request.group_id, request.id) <= 0 or not 1 <= request.buy_count <= 100
                                    or len(request.use_item_info) != 1 or request.use_item_info[0].type != 54
                                    or request.use_item_info[0].item_count <= 0):
        raise ValueError('Fishing shop requires a current product and explicit fishing coin payment')
    if name=='EquipSmelting' and (request.inven_index<=0 or not request.item_info or
                                 any(i.item_count<=0 or i.type not in (4,8) for i in request.item_info)):
        raise ValueError('Single smelting requires owned equipment and explicit positive payment')


@dataclass(frozen=True)
class PreparedCall:
    name: str
    request: Message

    @property
    def path(self):
        return ROUTES[self.name]['path']

    def serialize(self):
        if self.name not in ROUTES or self.request.DESCRIPTOR.name != ROUTES[self.name]['request']:
            raise TypeError('Prepared request type does not match its route')
        validate_request(self.name, self.request)
        return self.request.SerializeToString()


class Module:
    def __init__(self, api):
        self.api = api


class CapturedAPI:
    def __init__(self, client):
        self.client = client
        for name, module_type in MODULES.items():
            setattr(self, name, module_type(self))

    @classmethod
    def anonymous(cls, **client_options):
        return cls(APIClient(None, None, allow_anonymous=True, **client_options))

    def contract(self, name):
        name = name.strip('/')
        if name not in ROUTES:
            raise ValueError('Route has no verified protocol contract: ' + name)
        return ROUTES[name]

    def build(self, name, request=None, **parameters):
        route = self.contract(name)
        request_type = getattr(pb, route['request'])
        if request is not None and parameters:
            raise ValueError('Pass a request object or explicit fields, not both')
        if isinstance(request, Message):
            if request.DESCRIPTOR.name != route['request']:
                raise TypeError('Request message type does not match ' + route['path'])
            obj = request_type.FromString(request.SerializeToString())
        else:
            parameters = parameters if request is None else request
            if 'seq' in parameters:
                raise ValueError('seq is allocated by the shared transport')
            obj = ParseDict(_json_value(parameters, request_type.DESCRIPTOR), request_type())
        validate_request(route['name'], obj)
        return PreparedCall(route['name'], obj)

    def parse_response(self, name, payload):
        route = self.contract(name)
        obj = getattr(pb, route['response']).FromString(payload)
        issues = wire_issues(payload, obj.DESCRIPTOR)
        if issues:
            raise ProtocolMismatch(str(issues))
        return obj

    def execute(self, call):
        if not isinstance(call, PreparedCall):
            raise TypeError('Expected a prepared request')
        route = self.contract(call.name)
        call.serialize()
        response = self.client.send_request(route['path'], call.request, getattr(pb, route['response']), retries=1)
        if response is not None:
            self.parse_response(call.name, response.SerializeToString())
        return response

    def call(self, name, request=None, **parameters):
        return self.execute(self.build(name, request, **parameters))

    def batch(self, calls):
        calls = list(calls)
        if not calls or len({call.path for call in calls}) != len(calls):
            raise ValueError('Batch requires nonempty distinct paths')
        for call in calls:
            route = self.contract(call.name)
            if not route['observed_in_batch']:
                raise ValueError('Batch use is not evidenced for ' + call.path)
        payload = [{'path': call.path, 'requestData': base64.b64encode(call.serialize()).decode('ascii')} for call in calls]
        responses = self.client.send_batch_request(payload, retries=1)
        if responses is None:
            return None
        for call in calls:
            response = responses.get(call.path)
            if response is not None:
                self.parse_response(call.name, response.SerializeToString())
        return responses


def _binding(route):
    name = route['name']
    def invoke(self, request=None, **parameters):
        return self.api.call(name, request, **parameters)
    invoke.__name__ = route['python_method']
    invoke.__doc__ = (route['method'] + ' ' + route['path'] + '\n' + route['request'] + ' -> ' + route['response'] +
                      '\nFields: ' + ', '.join(field['name'] for field in route['request_fields'] if field['name'] != 'seq') +
                      '\nExplicit live parameters required; no captured asset IDs are defaults. No automatic retries.')
    invoke.__signature__ = inspect.Signature([
        inspect.Parameter('self', inspect.Parameter.POSITIONAL_OR_KEYWORD),
        inspect.Parameter('request', inspect.Parameter.POSITIONAL_OR_KEYWORD, default=None),
        *[inspect.Parameter(field['name'], inspect.Parameter.KEYWORD_ONLY, default=None)
          for field in route['request_fields'] if field['name'] != 'seq']])
    return invoke


MODULES = {name: type(''.join(word.title() for word in name.split('_')) + 'Module', (Module,), {})
           for name in sorted({route['module'] for route in ROUTES.values()})}
for _route in ROUTES.values():
    setattr(MODULES[_route['module']], _route['python_method'], _binding(_route))
