"""Desempaque por altas: datos temporales, sin red ni biblioteca real."""
import asyncio
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import cherry_unpack as unpack
from third_party.cherry_dl import catalog
from third_party.cherry_dl.file_routing import COUNTER_NAMESPACES, LAYOUT_VERSION

sha = lambda data: hashlib.sha256(data).hexdigest()


class UnpackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / 'Artist'
        self.root.mkdir()
        self.db = self.root.parent / 'panopticon.db'
        asyncio.run(catalog.init_catalog(self.root))
        asyncio.run(catalog.ensure_layout_version(self.root, COUNTER_NAMESPACES, LAYOUT_VERSION))
        self.number = 0

    def add(self, name, data, **extra):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        asyncio.run(catalog.add_file(self.root, sha(data), name, 'https://x.test/' + name,
                                     len(data), extra.get('counter'), post_id='9',
                                     content_service='patreon'))
        return path

    def package(self, members, name=None):
        self.number += 1
        name = name or f'Comprimidos/arc-Artist-{self.number:05d}.zip'
        temporary = self.root.parent / 'x.zip'
        with zipfile.ZipFile(temporary, 'w') as out:
            for member, data in members:
                out.writestr(member, data)
        return self.add(name, temporary.read_bytes())

    def run_it(self, **options):
        library = unpack.Library(self.db)
        try:
            return asyncio.run(unpack.process(self.root, 'Artist', library, emit=lambda _: None,
                                              **options))
        finally:
            library.close()

    def panopticon(self, *rows):
        conn = sqlite3.connect(self.db)
        conn.execute('CREATE TABLE IF NOT EXISTS files(path TEXT,file_size INT,hash_original TEXT)')
        conn.executemany('INSERT INTO files VALUES(?,?,?)', rows)
        conn.commit()
        conn.close()

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob('*') if p.is_file()
                and not p.name.startswith('catalog.db') and '.cherry' not in p.as_posix()}

    def rows(self):
        return {r['hash']: r for r in asyncio.run(catalog.get_all_files(self.root))}

    def test_repeated_is_dropped_new_is_added_and_everything_else_untouched(self):
        self.add('Artist_00007.png', b'same')
        asyncio.run(catalog.ensure_counter_at_least(self.root, {'visual': 7}))
        package = self.package([('a/1.png', b'same'), ('a/2.png', b'new'), ('b/2.png', b'new'),
                                ('c.psd', b'psd'), ('__MACOSX/._2.png', b'z'), ('Thumbs.db', b't')])
        before = self.files()
        total, notes = self.run_it()
        after = self.files()
        self.assertFalse(notes)
        self.assertEqual((total['nuevo'], total['repetido'], total['ignorado']), (2, 2, 2))
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(set(after) - set(before),
                         {'Artist_00008.png', 'Proyectos/pro-Artist-00001.psd'})
        row = self.rows()[sha(b'new')]
        self.assertEqual((row['filename'], row['content_role'], row['post_id'], row['counter']),
                         ('Artist_00008.png', 'archive_member', '9', 8))
        self.assertTrue(package.is_file())
        self.assertFalse(list((self.root / '.cherry-archives').glob('unpack-*')))

    def test_second_run_does_nothing(self):
        self.package([('1.png', b'one')])
        self.run_it()
        state = self.files(), self.rows()
        with patch.object(unpack.archives, '_extract', side_effect=AssertionError):
            total, notes = self.run_it()
        self.assertEqual((total['ya_procesados'], notes), (1, []))
        self.assertEqual((self.files(), self.rows()), state)

    def test_discarded_images_do_not_come_back(self):
        self.add('Artist_00001.png', b'discarded').unlink()
        asyncio.run(catalog.add_file(self.root, sha(b'purged'), '_purged_' + sha(b'purged')))
        self.package([('1.png', b'discarded'), ('2.png', b'purged')])
        total, _ = self.run_it()
        self.assertEqual((total['repetido'], total['nuevo']), (2, 0))
        self.assertEqual(len(self.files()), 1)

    def test_archived_name_in_panopticon_keeps_its_number(self):
        base = self.root.as_posix()
        self.panopticon((base + '/Artist_00041.png', 1, 'x'), (base + ' two/Artist_00099.png', 1, 'y'))
        self.package([('1.png', b'one')])
        self.run_it()
        self.assertIn('Artist_00042.png', self.files())

    def test_content_known_only_by_panopticon_returns_only_with_restore(self):
        moved = self.root.parent / 'curated.png'
        moved.write_bytes(b'moved')
        self.panopticon((self.root.as_posix() + '/Artist_00003.png', 4, sha(b'gone')),
                        (moved.as_posix(), 5, sha(b'moved')))
        self.package([('1.png', b'gone'), ('2.png', b'moved'), ('3.png', b'new')])
        total, _ = self.run_it()
        self.assertEqual((total['retirado'], total['repetido'], total['nuevo']), (1, 1, 1))
        self.assertNotIn(b'gone', self.files().values())
        self.assertEqual(self.run_it()[0]['ya_procesados'], 1)
        total, _ = self.run_it(restore=True)
        self.assertEqual((total['nuevo'], total['repetido']), (1, 2))
        self.assertEqual(self.rows()[sha(b'gone')]['filename'], 'Artist_00005.png')
        self.assertEqual(self.run_it(restore=True)[0]['ya_procesados'], 1)

    def test_programs_encrypted_broken_and_changed_packages_stay_whole(self):
        self.package([('game/run.exe', b'x'), ('game/1.png', b'art')])
        self.add('Comprimidos/arc-Artist-00090.zip', b'not a zip')
        self.package([('1.png', b'late')]).write_bytes(b'changed')
        self.add('Comprimidos/arc-Artist-00091.7z', b'7z')
        before = self.files()
        total, notes = self.run_it()
        self.assertEqual((total['omitidos'], total['errores'], len(notes)), (2, 2, 4))
        self.assertEqual(self.files(), before)

    def test_unsafe_member_names_never_leave_the_project(self):
        self.package([('../../evil.png', b'evil')])
        self.run_it()
        self.assertIn('Artist_00001.png', self.files())
        self.assertFalse((self.root.parent / 'evil.png').exists())

    def test_interruption_between_move_and_catalog_resumes_without_copies(self):
        self.package([('1.png', b'one'), ('2.png', b'two')])
        with patch.object(catalog, 'add_archive_members', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_it()
        self.assertNotIn(sha(b'one'), self.rows())
        total, notes = self.run_it()
        self.assertFalse(notes)
        self.assertEqual({k: v for k, v in self.files().items() if k.endswith('.png')},
                         {'Artist_00001.png': b'one', 'Artist_00002.png': b'two'})
        self.assertEqual(self.rows()[sha(b'two')]['filename'], 'Artist_00002.png')

    def test_nested_and_uncatalogued_packages(self):
        inner = self.root.parent / 'inner.zip'
        with zipfile.ZipFile(inner, 'w') as out:
            out.writestr('deep.png', b'deep')
        outer = self.root / 'Comprimidos' / 'manual.zip'
        outer.parent.mkdir()
        with zipfile.ZipFile(outer, 'w') as out:
            out.writestr('inner.zip', inner.read_bytes())
        total, notes = self.run_it()
        self.assertFalse(notes)
        self.assertEqual(total['paquetes'], 2)
        self.assertIn(sha(b'deep'), self.rows())

    def test_old_manifest_counts_only_while_members_are_catalogued(self):
        package = self.package([('1.png', b'one')])
        digest = sha(package.read_bytes())
        state = self.root / '.cherry-archives'
        state.mkdir()
        (state / f'{digest}.json').write_text(json.dumps(
            {'archive': {'hash': digest}, 'state': 'completed', 'entries': [{'hash': sha(b'one')}]}))
        self.assertEqual(self.run_it()[0]['nuevo'], 1)

    def test_preview_writes_nothing(self):
        self.package([('1.png', b'one'), ('2.png', b'two')])
        snap = {p: p.stat().st_mtime_ns for p in self.root.rglob('*')}
        total, _ = asyncio.run(unpack.preview(self.root, unpack.Library(self.db)))
        self.assertEqual((total['paquetes'], total['nuevos_seguros']), (1, 2))
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.root.rglob('*')}, snap)

    def test_folder_without_profile_keeps_the_name_of_its_files(self):
        for name in ('Artist60_00001.png', 'Comprimidos/arc-Artist60-00001.zip', 'suelta.png'):
            self.add(name, name.encode())
        self.assertEqual(asyncio.run(unpack.used_name(self.root)), 'Artist60')

    def test_busy_project_is_not_touched(self):
        self.package([('1.png', b'one')])
        with unpack.profile_scope(self.root), self.assertRaisesRegex(ValueError, 'busy'):
            self.run_it()


if __name__ == '__main__':
    unittest.main()
