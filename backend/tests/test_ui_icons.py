"""Offline icon mapping checks, independent of game sessions and Unity caches."""
import base64
from pathlib import Path
import json
import struct
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from extract_ui_icons import bundle_options, icon_references
from extract_ui_artwork import artwork_references


class IconMappingTests(unittest.TestCase):
    def test_catalog_uses_bundle_request_options_not_guessed_path(self):
        options = {'m_BundleName': '1' * 32, 'm_Hash': '2' * 32}
        encoded = json.dumps(options).encode('utf-16-le')
        extra = b'\x07\x01A\x01B' + struct.pack('<i', len(encoded)) + encoded
        c = {'m_EntryDataString': base64.b64encode(struct.pack('<i7i', 1, 0, 0, -1, 0, 0, 0, 0)).decode(),
             'm_ExtraDataString': base64.b64encode(extra).decode(), 'm_InternalIds': ['local.bundle'],
             'm_ProviderIds': ['UnityEngine.ResourceManagement.ResourceProviders.AssetBundleProvider']}
        self.assertEqual(list(bundle_options(c)), [('local.bundle', options)])
        c['m_EntryDataString'] = base64.b64encode(struct.pack('<i', 2)).decode()
        with self.assertRaises(ValueError): list(bundle_options(c))

    def test_exact_namespace_and_design_relations(self):
        class Tables:
            def rows(self, name):
                return {
                    'EquipmentTable': {1: NS(iconSpriteName='sword')},
                    'ResourceTable': {1: NS(iconSpriteName='material')},
                    'CostumeDesignTable': {101: NS(faceIconName='face', iconSpriteName='clothes'),
                                           102: NS(faceIconName='skin', iconSpriteName='skin-clothes')},
                    'CostumeTable': {99: NS(connectedCostumeDesignId=[101, 102]),
                                     100: NS(connectedCostumeDesignId=[])},
                    'CharTable': {10: NS(defaultCostumeId=99, uniqueCharId=1)},
                    'CurrencyTable': {4: NS(iconSpriteNameLarge='gold', iconSpriteNameSmall='small-gold')},
                    'FriendshipCostumeTable': {9: NS(id=9, costumeId=99)},
                    'DatingCostumeTable': {5: NS(episodeGroupId=5, costumeId=99)},
                }.get(name, {})
        refs = icon_references(Tables())
        self.assertEqual(refs['equipment:1'], 'sword')
        self.assertEqual(refs['resource:1'], 'material')
        self.assertEqual(refs['costume:99'], 'face')
        self.assertEqual(refs['character:10'], 'face')
        self.assertEqual(refs['unique_character:1'], 'face')
        self.assertEqual(refs['costume_design:102'], 'skin')
        self.assertEqual(refs['costume_card:102'], 'skin-clothes')
        self.assertEqual(refs['currency:4'], 'gold')
        self.assertEqual(refs['friendship:9'], 'face')
        self.assertEqual(refs['dating:5'], 'face')
        self.assertNotIn('costume:100', refs)
        self.assertNotIn('currency:41', refs)


class ArtworkMappingTests(unittest.TestCase):
    def test_illustrations_follow_design_and_default_costume_not_head_icons(self):
        class Tables:
            def rows(self, name):
                return {
                    'CostumeDesignTable': {101: NS(illustName='full', inventoryIllustName='card', simpleIllustName='white-mask'),
                                           102: NS(illustName='skin-full', inventoryIllustName='skin-card')},
                    'CostumeTable': {99: NS(connectedCostumeDesignId=[101, 102]),
                                     100: NS(connectedCostumeDesignId=[])},
                    'CharTable': {10: NS(defaultCostumeId=99)},
                }.get(name, {})
        refs = artwork_references(Tables())
        self.assertEqual(refs['costume_design:102'], ['skin-full', 'skin-card'])
        self.assertEqual(refs['costume:99'], ['full', 'card'])
        self.assertEqual(refs['character:10'], ['full', 'card'])
        self.assertNotIn('costume:100', refs)
        self.assertNotIn('white-mask', {name for names in refs.values() for name in names})

    def test_missing_default_design_does_not_select_another_skin(self):
        class Tables:
            def rows(self, name):
                return {
                    'CostumeDesignTable': {102: NS(illustName='', inventoryIllustName='skin-card')},
                    'CostumeTable': {99: NS(connectedCostumeDesignId=[101, 102])},
                    'CharTable': {10: NS(defaultCostumeId=99)},
                }.get(name, {})
        refs = artwork_references(Tables())
        self.assertEqual(refs, {'costume_design:102': ['skin-card']})


if __name__ == '__main__': unittest.main()
