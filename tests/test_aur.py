import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('update_pkgbuild', str(ROOT / 'aur/update-pkgbuild'))
spec = importlib.util.spec_from_loader('update_pkgbuild', loader)
update_pkgbuild = importlib.util.module_from_spec(spec)
loader.exec_module(update_pkgbuild)

OLD_SHA = 'a' * 64
NEW_SHA = 'b' * 64
RECIPE = f"""pkgname=gufo
pkgver=0.40.0
pkgrel=2
source=("${{pkgname}}-${{pkgver}}.tar.gz::${{url}}/archive/refs/tags/v${{pkgver}}.tar.gz")
sha256sums=('{OLD_SHA}')

build() {{
  cmake --build build
}}
"""


class UpdatePkgbuildTests(unittest.TestCase):
    def test_new_version_resets_pkgrel_and_keeps_the_rest(self):
        updated = update_pkgbuild.set_release(RECIPE, '0.41.0', NEW_SHA)
        self.assertEqual(updated, RECIPE.replace('pkgver=0.40.0', 'pkgver=0.41.0')
                         .replace('pkgrel=2', 'pkgrel=1').replace(OLD_SHA, NEW_SHA))

    def test_same_version_keeps_pkgrel(self):
        updated = update_pkgbuild.set_release(RECIPE, '0.40.0', NEW_SHA)
        self.assertIn('pkgrel=2\n', updated)
        self.assertIn(NEW_SHA, updated)

    def test_refuses_recipes_it_cannot_update_exactly(self):
        for recipe in (RECIPE.replace(f"('{OLD_SHA}')", f"('{OLD_SHA}' 'SKIP')"),
                       RECIPE + 'pkgver=0.39.0\n',
                       RECIPE.replace('pkgrel=2\n', '')):
            with self.subTest(recipe=recipe), self.assertRaises(ValueError):
                update_pkgbuild.set_release(recipe, '0.41.0', NEW_SHA)
        for version, sha in (('v0.41.0', NEW_SHA), ('0.41', NEW_SHA), ('0.41.0', 'B' * 64)):
            with self.subTest(version=version), self.assertRaises(ValueError):
                update_pkgbuild.set_release(RECIPE, version, sha)


def git(*args, cwd):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class FakeCodeberg(BaseHTTPRequestHandler):
    """The two Forgejo API calls propose-codeberg makes after its push."""

    pulls = []
    requests = []

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.requests.append(('GET', self.path, self.headers['Authorization'], None))
        page = int(self.path.rsplit('page=', 1)[1])
        self.reply(200, self.pulls[(page - 1) * 50:page * 50])

    def do_PATCH(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.requests.append(('PATCH', self.path, self.headers['Authorization'], body))
        self.reply(200, {'assignees': [{'login': login} for login in body['assignees']]})


class ProposeCodebergTests(unittest.TestCase):
    """Runs aur/propose-codeberg against a local Git remote with a fake makepkg."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ['rm', '-rf', str(self.tmp)])
        self.tarball = self.tmp / 'source.tar.gz'
        self.tarball.write_bytes(b'release source')
        self.sha = hashlib.sha256(b'release source').hexdigest()

        # A copy of the toolboxes aur/ directory whose recipe the tests edit.
        self.aur = self.tmp / 'aur'
        (self.aur / 'gufo').mkdir(parents=True)
        for name in ('propose-codeberg', 'update-pkgbuild'):
            (self.aur / name).write_bytes((ROOT / 'aur' / name).read_bytes())
            (self.aur / name).chmod(0o755)
        (self.aur / 'gufo/PKGBUILD').write_text(RECIPE)

        # makepkg --printsrcinfo stand-in: echo the release fields.
        bin_dir = self.tmp / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'makepkg').write_text('#!/bin/sh\ngrep -E "^(pkgver|pkgrel|sha256sums)=" PKGBUILD\n')
        (bin_dir / 'makepkg').chmod(0o755)
        # The Codeberg API, so no test reaches the network.
        FakeCodeberg.pulls, FakeCodeberg.requests = [], []
        server = ThreadingHTTPServer(('127.0.0.1', 0), FakeCodeberg)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}',
                    'SOURCE_TARBALL': str(self.tarball), 'CODEBERG_URL': str(self.tmp / 'remote.git'),
                    'CODEBERG_API': f'http://127.0.0.1:{server.server_port}/api/v1',
                    'GIT_AUTHOR_NAME': 'test', 'GIT_AUTHOR_EMAIL': 'test@example.invalid',
                    'GIT_COMMITTER_NAME': 'test', 'GIT_COMMITTER_EMAIL': 'test@example.invalid'}

        # The maintainer's repository, synced at its first commit.
        self.upstream = self.tmp / 'upstream'
        (self.upstream / 'gufo').mkdir(parents=True)
        (self.upstream / 'other').mkdir()
        (self.upstream / 'gufo/PKGBUILD').write_text(RECIPE)
        (self.upstream / 'gufo/.SRCINFO').write_text('stale\n')
        (self.upstream / 'other/PKGBUILD').write_text('pkgname=other\n')
        git('init', '-q', '-b', 'main', cwd=self.upstream)
        self.commit('initial')
        (self.aur / 'codeberg-base').write_text(git('rev-parse', 'HEAD', cwd=self.upstream))

    def commit(self, message):
        git('add', '-A', cwd=self.upstream)
        git('-c', 'user.name=m', '-c', 'user.email=m@example.invalid', 'commit', '-q', '-m', message,
            cwd=self.upstream)
        subprocess.run(['rm', '-rf', str(self.tmp / 'remote.git')], check=True)
        git('clone', '-q', '--bare', str(self.upstream), str(self.tmp / 'remote.git'), cwd=self.tmp)
        git('config', 'receive.advertisePushOptions', 'true', cwd=self.tmp / 'remote.git')

    def propose(self, *args, tag='v0.41.0', **env):
        return subprocess.run([str(self.aur / 'propose-codeberg'), *args, tag], cwd=self.tmp,
                              env={**self.env, **env}, capture_output=True, text=True)

    def test_dry_run_bumps_codebergs_recipe_and_keeps_its_edits(self):
        with open(self.upstream / 'gufo/PKGBUILD', 'a') as recipe:
            recipe.write('# maintainer edit\n')
        self.commit('maintainer edit')
        result = self.propose('--dry-run', OUT_DIR=str(self.tmp / 'out'))
        self.assertEqual(result.returncode, 0, result.stderr)
        diff = (self.tmp / 'out/gufo-0.41.0.diff').read_text()
        self.assertIn('+pkgver=0.41.0', diff)
        self.assertIn('+pkgrel=1', diff)
        self.assertIn(f"+sha256sums=('{self.sha}')", diff)
        self.assertNotIn('maintainer edit', diff)
        self.assertNotIn('other/', diff)
        self.assertIn('Dry run', result.stdout)
        self.assertNotIn('refs/for', git('for-each-ref', cwd=self.tmp / 'remote.git'))

    def test_carries_toolboxes_recipe_changes(self):
        with open(self.aur / 'gufo/PKGBUILD', 'a') as recipe:
            recipe.write('# toolboxes fix\n')
        result = self.propose('--dry-run', OUT_DIR=str(self.tmp / 'out'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('+# toolboxes fix', (self.tmp / 'out/gufo-0.41.0.diff').read_text())
        self.assertNotIn('::warning::', result.stdout)

    def test_stops_when_both_sides_changed_the_recipe(self):
        with open(self.aur / 'gufo/PKGBUILD', 'a') as recipe:
            recipe.write('# toolboxes fix\n')
        with open(self.upstream / 'gufo/PKGBUILD', 'a') as recipe:
            recipe.write('# maintainer edit\n')
        self.commit('maintainer edit')
        result = self.propose('--dry-run')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Both aur/gufo and Codeberg changed the recipe', result.stderr)

    def test_bumps_when_codeberg_merged_the_carried_changes(self):
        for recipe in (self.aur / 'gufo/PKGBUILD', self.upstream / 'gufo/PKGBUILD'):
            with open(recipe, 'a') as file:
                file.write('# toolboxes fix\n')
        self.commit('merged the carried fix')
        result = self.propose('--dry-run', OUT_DIR=str(self.tmp / 'out'))
        self.assertEqual(result.returncode, 0, result.stderr)
        diff = (self.tmp / 'out/gufo-0.41.0.diff').read_text()
        self.assertIn('+pkgver=0.41.0', diff)
        self.assertNotIn('toolboxes fix', diff)

    def test_skips_versions_codeberg_already_has(self):
        for tag in ('v0.40.0', 'v0.39.9'):
            with self.subTest(tag=tag):
                result = self.propose('--dry-run', tag=tag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('already packages gufo 0.40.0', result.stdout)

    def test_requires_credentials_unless_dry_run(self):
        result = self.propose(CODEBERG_USER='', CODEBERG_TOKEN='')
        self.assertEqual(result.returncode, 2)

    def test_pushes_an_agit_pull_request_ref(self):
        result = self.propose(CODEBERG_USER='gufo-bot', CODEBERG_TOKEN='secret-token')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('secret-token', result.stdout + result.stderr)
        remote = self.tmp / 'remote.git'
        ref = 'refs/for/main/gufo-0.41.0'
        self.assertEqual(git('log', '-1', '--format=%an|%s', ref, cwd=remote).strip(),
                         'gufo-bot|Update packages: gufo')
        self.assertEqual(git('diff', '--name-only', 'main', ref, cwd=remote).split(),
                         ['gufo/.SRCINFO', 'gufo/PKGBUILD'])
        self.assertIn('pkgver=0.41.0', git('show', f'{ref}:gufo/PKGBUILD', cwd=remote))

    def test_assigns_the_pull_request_to_the_maintainer(self):
        other = {'title': 'gufo: update to 0.41.0', 'user': {'login': 'someone-else'}, 'number': 3}
        FakeCodeberg.pulls = [other] * 50 + [
            {'title': 'gufo: update to 0.41.0', 'user': {'login': 'gufo-bot'}, 'number': 7}]
        result = self.propose(CODEBERG_USER='gufo-bot', CODEBERG_TOKEN='secret-token')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Assigned pull request #7 to radupotop.', result.stdout)
        self.assertNotIn('::warning::', result.stdout)
        self.assertEqual(FakeCodeberg.requests[-1],
                         ('PATCH', '/api/v1/repos/radupotop/pkgbuilds/issues/7', 'token secret-token',
                          {'assignees': ['radupotop']}))

    def test_warns_when_it_cannot_assign(self):
        result = self.propose(CODEBERG_USER='gufo-bot', CODEBERG_TOKEN='secret-token')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('no open pull request titled "gufo: update to 0.41.0" by gufo-bot', result.stderr)
        self.assertIn('::warning::Could not assign the Codeberg pull request to radupotop', result.stdout)
        self.assertNotIn('secret-token', result.stdout + result.stderr)

    def test_empty_assignee_skips_the_api(self):
        result = self.propose(CODEBERG_USER='gufo-bot', CODEBERG_TOKEN='secret-token', CODEBERG_ASSIGNEE='')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(FakeCodeberg.requests, [])


if __name__ == '__main__':
    unittest.main()
