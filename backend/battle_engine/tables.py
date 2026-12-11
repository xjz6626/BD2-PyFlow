"""Read current design protobuf rows from local decrypted SQLite snapshots.

No guessed constants, remote requests or table-name-derived protobuf fields.
The actual descriptors and each database's primary-key columns are used.
"""
import json
from contextlib import closing
import sqlite3
from pathlib import Path
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

class DesignTables:
    def __init__(self, directory, descriptors):
        self.directory = Path(directory).resolve()
        records = json.loads((self.directory / 'index.json').read_text(encoding='utf-8-sig'))
        self.databases = {}
        self.database_packages = {}
        for record in records:
            # Indexes may have been copied from a different checkout.
            path = self.directory / Path(record['database']).name
            package = record.get('package')
            if package is not None:
                if not isinstance(package, str) or not package:
                    raise ValueError('Invalid extracted database package')
                previous = self.database_packages.get(path)
                if previous is not None and previous != package:
                    raise ValueError('One extracted database has conflicting package identities')
                self.database_packages[path] = package
            for table in record['tables']:
                self.databases.setdefault(table, []).append(path)
        self.pool = descriptor_pool.DescriptorPool()
        schema = descriptor_pb2.FileDescriptorSet.FromString(Path(descriptors).read_bytes())
        pending = list(schema.file)
        while pending:
            remaining = []
            for file in pending:
                try:
                    self.pool.Add(file)
                except TypeError:
                    remaining.append(file)
            if len(remaining) == len(pending):
                raise ValueError('Unresolved design descriptor dependencies')
            pending = remaining
        self.types = {}
        for file in schema.file:
            for message in file.message_type:
                self.types.setdefault(message.name, []).append(file.package + '.' + message.name)
        self.cache = {}

    def rows(self, name, *, package=None):
        if name not in self.databases:
            raise KeyError('No extracted design table: ' + name)
        cache_key = name, package
        if cache_key in self.cache:
            return self.cache[cache_key]
        names = self.types.get(name, [])
        if package is not None:
            names = [value for value in names if value.rsplit('.', 1)[0] == package]
        if len(names) != 1:
            raise ValueError('Ambiguous or missing design message: ' + name)
        cls = message_factory.GetMessageClass(self.pool.FindMessageTypeByName(names[0]))
        # Duplicate pack tables must be selected deliberately, never concatenated.
        if len(self.databases[name]) != 1:
            raise ValueError('Multiple database sources require explicit pack selection: ' + name)
        path = self.databases[name][0]
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
            columns = conn.execute('PRAGMA table_info("' + name + '")').fetchall()
            primary = [c[1] for c in sorted(columns, key=lambda c: c[5]) if c[5]]
            result = {}
            selected = ','.join('"' + col + '"' for col in primary + ['ProtoBuf'])
            for row in conn.execute('SELECT ' + selected + ' FROM "' + name + '"'):
                key = tuple(row[:-1])
                key = key[0] if len(key) == 1 else key
                result[key] = cls.FromString(row[-1])
        self.cache[cache_key] = result
        return result

    def get(self, name, key, *, package=None):
        try:
            # Return a fresh message to keep the cached reference data immutable.
            value = self.rows(name, package=package)[key]
        except KeyError as exc:
            raise KeyError(f'Missing current design row: {name} {key!r}') from exc
        return type(value).FromString(value.SerializeToString())

    def pack_row(self, name, key, *, pack_id):
        """Read one explicitly scoped, globally identified pack row.

        Pack database filenames are content hashes, not pack numbers. Never
        concatenate those databases or pick the first matching schema. The
        caller supplies the pack namespace and a complete primary key; an
        ambiguous database match remains an error (even for identical bytes).
        """
        package = 'Proto.Design.common' if pack_id == 'common' else f'Proto.Design.pack{int(pack_id)}'
        full_name = package + '.' + name
        if full_name not in self.types.get(name, ()):
            raise KeyError('No extracted pack schema: ' + full_name)
        cache_key = ('pack_row', full_name, key)
        if cache_key not in self.cache:
            cls = message_factory.GetMessageClass(self.pool.FindMessageTypeByName(full_name))
            matches = []
            for path in self.databases.get(name, ()):
                declared = self.database_packages.get(path)
                if declared is not None and declared != package.rsplit('.', 1)[-1]:
                    continue
                common = path in self.databases.get('CharTable', ())
                if common != (pack_id == 'common'):
                    continue
                with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
                    columns = conn.execute('PRAGMA table_info("' + name + '")').fetchall()
                    primary = [c[1] for c in sorted(columns, key=lambda c: c[5]) if c[5]]
                    values = key if isinstance(key, tuple) else (key,)
                    if len(values) != len(primary):
                        raise ValueError('Pack row requires its complete primary key')
                    where = ' AND '.join('"' + column + '" = ?' for column in primary)
                    found = conn.execute('SELECT ProtoBuf FROM "' + name + '" WHERE ' + where, values).fetchall()
                    matches.extend((path, cls.FromString(row[0])) for row in found)
            if len(matches) != 1:
                raise ValueError(f'Expected one database for {full_name} {key!r}; found {len(matches)}')
            self.cache[cache_key] = matches[0][1]
        value = self.cache[cache_key]
        return type(value).FromString(value.SerializeToString())
