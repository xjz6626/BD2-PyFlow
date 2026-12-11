"""Current-match PvP settlement and explicit offline simulation adapters."""
from dataclasses import asdict
from .inputs import PvpInput, clone, team_source
from .runtime import PvpBattle
from .targeting import UnsupportedBattleMechanism


class PythonPvpResultProvider:
    def __init__(self, tables, deck, characters, costumes, equipment, awakening):
        self.tables = tables
        self.messages = tuple(clone(m) for m in (deck, characters, costumes, equipment, awakening))
        self.battle = None
        self.outcome = None
        self.finish = None
        self.preflight = None
        self.finish_source = None

    @classmethod
    def capture(cls, tables, api):
        """Freeze the current account inputs BEFORE matchmaking consumes a ticket."""
        messages = []
        for name in ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo'):
            message = api.call(name)
            if message is None:
                raise RuntimeError('Cannot freeze current pre-match ' + name)
            messages.append(message)
        provider = cls(tables, *messages)
        provider.validate_own_team()
        return provider

    def validate_own_team(self):
        """Check frozen own configuration before matching, without a battle.

        Matching supplies collection buffs and the opponent later. Empty buffs
        are safe here only because this path never calculates stats or results.
        The summary is separate from report() to preserve calculation evidence.
        """
        deck, characters, costumes, equipment, awakening = self.messages
        self.preflight = None
        own = team_source(self.tables, deck.attack_deck_info, characters.char_info,
                          costumes.costume_info, equipment.equip_info, (),
                          awakening.char_awake_info, deck.attack_deck_item_info)
        self.preflight = PvpBattle.validate_own_team_configuration(self.tables, own)
        present = {item.inven_index for item in equipment.equip_info}
        active = {actor.character.inven_index for actor in own.actors}
        stale = sum(bool(item.equip_inven_index) and item.equip_inven_index not in present
                    for override in deck.attack_deck_item_info if override.char_inven_index in active
                    for item in override.equip_info)
        if stale:
            self.preflight.update(ignored_equipment_references=stale,
                equipment_note='竞技场预设含已不在当前库存中的装备引用；按原客户端规则视为空槽，仅使用仍存在的装备，不替换配装。')
        return self.preflight

    def __call__(self, matched, state):
        if state is None or state.DESCRIPTOR.name != 'BattleVerifyStateResponse':
            raise ValueError('A current server battle-state observation is required')
        inputs = PvpInput.from_messages(self.tables, matched, *self.messages)
        self.battle = PvpBattle(self.tables, inputs)
        self.outcome = self.battle.run()
        if self.outcome.winner not in ('blue', 'red'):
            raise UnsupportedBattleMechanism('A terminal computed winner is required')
        # Client settlement builder 0x06007BCB/0x06007C0C: BLUE SURVIVORS,
        # CharTable.Type == 0. This field is not a list of enemy deaths.
        survivors = [u.identity for u in self.battle.teams['blue']
                     if not u.is_dead() and self.tables.get('CharTable', u.char_id).type == 0]
        # Original BattleResult enum constants (dnlib): BLUE_WIN=1, RED_WIN=2.
        self.finish = {'battle_result': 1 if self.outcome.winner == 'blue' else 2,
                       'end_inven_index': survivors}
        self.finish_source = 'independent_calculation'
        return dict(self.finish)

    def client_skip(self, matched, state):
        """Use this match's verified result without running a local simulation."""
        from arena_rules import arena_client_skip_finish
        # Providers may be reused by offline callers. A skip report must not
        # attach a previous simulation's outcome or trace to this match.
        self.battle = self.outcome = self.finish = self.finish_source = None
        inputs = PvpInput.from_messages(self.tables, matched, *self.messages)
        verified_finish = arena_client_skip_finish(self.tables, inputs, state)
        self.finish = verified_finish
        self.finish_source = 'current_match_client_verified_skip'
        return dict(self.finish)

    def report(self):
        result = {'kind': 'pure Python calculation from current pre-match protobufs',
                  'outcome': asdict(self.outcome) if self.outcome else None,
                  'finish': self.finish, 'trace': self.battle.trace if self.battle else []}
        if self.finish_source == 'current_match_client_verified_skip':
            result.update(kind='current-match client verified skip; no local battle simulation',
                          finish_source=self.finish_source,
                          independent_calculation_status='not_run')
        return result
