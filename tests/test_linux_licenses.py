import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('collect_licenses', str(ROOT / 'linux/collect-licenses'))
spec = importlib.util.spec_from_loader('collect_licenses', loader)
collect_licenses = importlib.util.module_from_spec(spec)
loader.exec_module(collect_licenses)

# A source tree with license files at the depths upstream projects use, and
# files the collector must leave out.
TREE = {
    'COPYING': 'GPL',
    'COPYINGv3': 'GPL-3',
    'LICENSES': 'summary',
    'docs/licenses/MIT.txt': 'MIT',
    'llvm/LICENSE.TXT': 'Apache-2.0 WITH LLVM-exception',
    'projects/clr/LICENSE.md': 'MIT',
    'projects/clr/third_party/x/LICENSE': 'too deep',
    'tests/LICENSE': 'test fixture',
    'src/license.c': 'code',
    'README': 'readme',
}
EXPECTED = ['COPYING', 'COPYING.LESSERv2', 'COPYING.LIB', 'COPYINGv3', 'LICENSES', 'docs/licenses/MIT.txt',
            'llvm/LICENSE.TXT', 'projects/clr/LICENSE.md']


def write_tree(directory):
    for relative, text in TREE.items():
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    # glibc's COPYING.LIB is a link to COPYING.LESSERv2. A link out of the
    # source is never followed.
    (directory / 'COPYING.LESSERv2').write_text('LGPL')
    (directory / 'COPYING.LIB').symlink_to('COPYING.LESSERv2')
    (directory / 'NOTICE').symlink_to('/etc/hostname')


class CollectLicensesTests(unittest.TestCase):
    def test_directory_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, out = Path(temporary, 'source'), Path(temporary, 'out')
            write_tree(source)
            self.assertEqual(sorted(collect_licenses.extract(source, out)), EXPECTED)
            self.assertEqual((out / 'COPYING.LIB').read_text(), 'LGPL')

    def test_tarball_source_strips_its_top_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary, 'tree')
            write_tree(tree / 'pkg-1.0')
            tarball = Path(temporary, 'pkg-1.0.tar.xz')
            subprocess.run(['tar', '-cJf', str(tarball), '-C', str(tree), 'pkg-1.0'], check=True)
            out = Path(temporary, 'out')
            self.assertEqual(sorted(collect_licenses.extract(tarball, out)), EXPECTED)
            self.assertEqual((out / 'llvm/LICENSE.TXT').read_text(), 'Apache-2.0 WITH LLVM-exception')

    def test_zip_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary, 'pkg.zip')
            with zipfile.ZipFile(archive, 'w') as file:
                for relative, text in {**TREE, 'COPYING.LESSERv2': 'LGPL', 'COPYING.LIB': 'LGPL'}.items():
                    file.writestr(f'pkg-main/{relative}', text)
            out = Path(temporary, 'out')
            self.assertEqual(sorted(collect_licenses.extract(archive, out)), EXPECTED)

    def test_single_file_source_has_no_licenses(self):
        with tempfile.TemporaryDirectory() as temporary:
            patch = Path(temporary, 'fix.patch')
            patch.write_text('--- a\n+++ b\n')
            self.assertEqual(collect_licenses.extract(patch, Path(temporary, 'out')), [])

    def test_notice_files_keep_a_header_license_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, out = Path(temporary, 'source'), Path(temporary, 'out')
            source.mkdir()
            header = '/*\n * Copyright 1999\n * Permission is hereby granted\n */\n'
            (source / 'xf86drm.h').write_text(header + '\n#ifndef X\nint f(void);\n')
            self.assertEqual(collect_licenses.extract(source, out, ['xf86drm.h']), ['xf86drm.h'])
            self.assertEqual((out / 'xf86drm.h').read_text(), header)

    def test_unreadable_tarball_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            broken = Path(temporary, 'pkg-1.0.tar.gz')
            broken.write_bytes(b'not a tarball')
            with self.assertRaises(subprocess.CalledProcessError):
                collect_licenses.extract(broken, Path(temporary, 'out'))

    def test_store_names(self):
        self.assertEqual(collect_licenses.strip_hash('pqyiidz5mi73wv5f91d48s9plcqyj5bz-glibc-2.44-57'),
                         'glibc-2.44-57')
        self.assertEqual(collect_licenses.strip_hash('glibc-2.44.tar.xz'), 'glibc-2.44.tar.xz')
        self.assertEqual(collect_licenses.as_list('a b'), ['a', 'b'])
        self.assertEqual(collect_licenses.as_list(['a']), ['a'])
        self.assertEqual(collect_licenses.as_list(None), [])


if __name__ == '__main__':
    unittest.main()
