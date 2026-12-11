"""Account inventory refresh and offline equipment plans for client 2.38.11.

Queries use the existing authenticated APIClient. Plans deliberately have no send
method: removing assets requires a separately reviewed execution authorization.
"""
from dataclasses import dataclass
import base64
import protos_pb2 as pb


@dataclass
class InventorySnapshot:
    items: object
    characters: object
    costumes: object
    equipment: object


class InventoryRefreshError(RuntimeError):
    def __init__(self, path, completed):
        super().__init__('Inventory refresh failed at ' + path)
        self.path = path
        self.completed = tuple(completed)


class AccountInventory:
    def __init__(self, client):
        self.client = client

    def _query(self, name):
        return self.client.send_request('/' + name, getattr(pb, name + 'Request')(),
                                        getattr(pb, name + 'Response'), retries=1)

    def item_info(self):
        return self._query('ItemInfo')

    def char_info(self):
        return self._query('CharInfo')

    def costume_info(self):
        return self._query('CostumeInfo')

    def equip_info(self):
        return self._query('EquipInfo')

    def set_equipment_locked(self, snapshot, inven_index, locked):
        """Change only the selected owned equipment's lock flag; never retry."""
        request = equipment_lock_request(snapshot, inven_index, locked)
        return self.client.send_request('/EquipLock', request, pb.EquipLockResponse, retries=1)

    def toggle_item_keep(self, snapshot, inven_indices):
        """Toggle selected owned item flags from a fresh snapshot; never retry."""
        request = item_lock_request(snapshot, inven_indices)
        return self.client.send_request('/ItemLock', request, pb.ItemLockResponse, retries=1)

    def refresh(self):
        """Explicit Python refresh order; no claim this is the client's login order.

        All four client builders take only seq and require a valid login session.
        Stop on failure to avoid treating a partial snapshot as a complete one.
        """
        results = {}
        for name, key in [('ItemInfo', 'items'), ('CharInfo', 'characters'),
                          ('CostumeInfo', 'costumes'), ('EquipInfo', 'equipment')]:
            response = self._query(name)
            if response is None:
                raise InventoryRefreshError('/' + name, results)
            results[key] = response
        return InventorySnapshot(**results)

    def refresh_client_subset(self):
        """Reproduce the inventory subset of IntroUI.SetData (0x0601082F).

        ItemInfo -> CostumeInfo -> CharInfo are queued in its batch scope.
        EquipInfo is requested later by IntroUI callbacks 0x0601086E/871.
        This omits other intro modules; it does not reproduce the entire login.
        """
        batch = [{'path': '/' + name, 'requestData': base64.b64encode(
                    getattr(pb, name + 'Request')().SerializeToString()).decode('ascii')}
                 for name in ('ItemInfo', 'CostumeInfo', 'CharInfo')]
        responses = self.client.send_batch_request(batch, retries=1)
        for path in ('/ItemInfo', '/CostumeInfo', '/CharInfo'):
            if responses is None or responses.get(path) is None:
                raise InventoryRefreshError(path, ())
        equipment = self.equip_info()
        if equipment is None:
            raise InventoryRefreshError('/EquipInfo', ('items', 'costumes', 'characters'))
        return InventorySnapshot(responses['/ItemInfo'], responses['/CharInfo'],
                                 responses['/CostumeInfo'], equipment)


def equipment_lock_request(snapshot, inven_index, locked):
    """Client token 0x060070B7: boolean maps to int lock_flag 0/1."""
    _owned_equipment(snapshot, [inven_index])
    if not isinstance(locked, bool):
        raise ValueError('locked must be boolean')
    return pb.EquipLockRequest(inven_index=inven_index, lock_flag=int(locked))


def item_lock_request(snapshot, inven_indices):
    """Client token 0x060077E5 toggles each owned item's keep_flag."""
    indices = _indices(inven_indices)
    owned = {item.item_unique_id: item for item in snapshot.items.item_info}
    if any(index not in owned for index in indices):
        raise ValueError('Item is absent from the supplied inventory snapshot')
    return pb.ItemLockRequest(item_lock_info=[pb.ItemLockInfo(
        inven_index=index, keep_flag=1 if owned[index].keep_flag == 0 else 0) for index in indices])


def _indices(values):
    indices = list(values)
    if not indices or any(type(v) is not int or v <= 0 for v in indices):
        raise ValueError('Expected nonempty positive inventory indices')
    if len(set(indices)) != len(indices):
        raise ValueError('Duplicate inventory indices')
    return indices


def _owned_equipment(snapshot, indices):
    indices = _indices(indices)
    owned = {equip.inven_index: equip for equip in snapshot.equipment.equip_info}
    if any(index not in owned for index in indices):
        raise ValueError('Equipment is absent from the supplied inventory snapshot')
    return [owned[index] for index in indices]


@dataclass(frozen=True)
class EquipmentBreakPlan:
    """Offline only. No server-side result or reward is assumed."""
    indices: tuple

    def requests(self):
        # Client token 0x060070B9 sends at most 100 indices per request.
        return tuple(pb.EquipBreakRequest(inven_index=self.indices[start:start + 100])
                     for start in range(0, len(self.indices), 100))

    @staticmethod
    def parse_response(payload):
        return pb.EquipBreakResponse.FromString(payload)


def prepare_equipment_break(snapshot, inven_indices):
    indices = _indices(inven_indices)
    for equip in _owned_equipment(snapshot, indices):
        # Conservative local checks, not a substitute for the client's selection UI.
        if equip.use_char or equip.lock_flag or equip.keep_flag:
            raise ValueError('Equipped, locked or protected equipment cannot enter this plan')
    return EquipmentBreakPlan(tuple(indices))
