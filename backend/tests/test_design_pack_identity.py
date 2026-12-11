"""Pack-local primary keys must select their verified physical database."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from google.protobuf import descriptor_pb2

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from battle_engine.tables import DesignTables


class PackIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        schema=descriptor_pb2.FileDescriptorSet()
        for pack in (1,2):
            file=schema.file.add(name=f'pack{pack}.proto',package=f'Proto.Design.pack{pack}',syntax='proto3')
            message=file.message_type.add(name='BattleDeckTable')
            message.field.add(name='id',number=1,type=5,label=1)
            message.field.add(name='identity',number=2,type=5,label=1)
            with closing(sqlite3.connect(self.root/f'{pack}.db')) as conn:
                conn.execute('CREATE TABLE BattleDeckTable (id INTEGER PRIMARY KEY, ProtoBuf BLOB)')
                conn.execute('INSERT INTO BattleDeckTable VALUES (?,?)',(1,bytes([8,1,16,pack])))
                conn.commit()
        self.schema=self.root/'schema.pb';self.schema.write_bytes(schema.SerializeToString())
        self.records=[dict(database=f'{p}.db',package=f'pack{p}',tables=['BattleDeckTable'])for p in (1,2)]

    def tables(self):
        (self.root/'index.json').write_text(json.dumps(self.records),'utf-8')
        return DesignTables(self.root,self.schema)

    def test_explicit_physical_package_resolves_duplicate_primary_keys(self):
        tables=self.tables()
        self.assertEqual(tables.pack_row('BattleDeckTable',1,pack_id=1).identity,1)
        self.assertEqual(tables.pack_row('BattleDeckTable',1,pack_id=2).identity,2)

    def test_legacy_index_still_rejects_ambiguity(self):
        for row in self.records:row.pop('package')
        with self.assertRaisesRegex(ValueError,'found 2'):
            self.tables().pack_row('BattleDeckTable',1,pack_id=1)

    def test_wrong_package_is_not_used_as_a_fallback(self):
        self.records=self.records[1:]
        with self.assertRaisesRegex(ValueError,'found 0'):
            self.tables().pack_row('BattleDeckTable',1,pack_id=1)

    def test_conflicting_package_index_is_rejected(self):
        self.records.append(dict(self.records[0],package='pack2'))
        with self.assertRaisesRegex(ValueError,'conflicting'):
            self.tables()
