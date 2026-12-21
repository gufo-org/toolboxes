import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prune', ROOT / 'tools/prune-sha-images.py')
prune = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prune)


def version(tags, identity=1):
    return {'id': identity, 'metadata': {'container': {'tags': tags}}}


class CleanupTests(unittest.TestCase):
    def test_protects_shared_and_untagged_versions(self):
        for tags in ([], ['edge'], ['latest'], ['1.2.3'], ['sha-abc', 'edge'],
                     ['sha-abc', '1.2'], ['sha-abc', 'latest']):
            with self.subTest(tags=tags):
                self.assertFalse(prune.sha_only(version(tags)))
        self.assertTrue(prune.sha_only(version(['sha-abc', 'sha-def'])))

    def test_rechecks_tags_before_deleting(self):
        with patch.object(prune, 'api', side_effect=[
            json.dumps([version(['sha-abc'])]),
            json.dumps(version(['sha-abc', 'edge'])),
            '[]',
        ]) as api, patch('sys.argv', ['prune', '--apply']):
            prune.main()
        self.assertTrue(all(call.args[1:] != ('DELETE',) for call in api.call_args_list))

    def test_collects_pages_before_deletion(self):
        calls = []

        def api(path, method='GET'):
            calls.append((path, method))
            if 'gufo-dev' in path:
                return '[]'
            if '&page=1' in path:
                return json.dumps([version(['sha-a'], i) for i in range(100)])
            if '&page=2' in path:
                return '[]'
            return json.dumps(version(['sha-a'])) if method == 'GET' else ''

        with patch.object(prune, 'api', side_effect=api), patch('sys.argv', ['prune', '--apply']), patch('builtins.print'):
            prune.main()
        self.assertIn('page=2', calls[1][0])
        self.assertEqual(sum(method == 'DELETE' for _, method in calls), 100)

    def test_dry_run_does_not_delete(self):
        with patch.object(prune, 'api', side_effect=[
            json.dumps([version(['sha-a'])]), json.dumps(version(['sha-a'])), '[]',
        ]) as api, patch('sys.argv', ['prune']), patch('builtins.print'):
            prune.main()
        self.assertEqual(api.call_count, 3)


class MergeTests(unittest.TestCase):
    def test_merge_mode_and_revision_guard(self):
        for state in ('CLEAN', 'BLOCKED', 'UNKNOWN'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                gh = folder / 'gh'
                gh.write_text('#!/bin/sh\nif [ "$2" = view ]; then echo "$STATE"; else printf "%s\\n" "$@" > "$CAPTURE"; fi\n')
                gh.chmod(0o755)
                env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}',
                           STATE=state, CAPTURE=str(folder / 'args'))
                subprocess.run([str(ROOT / 'tools/merge-dependency-pr'), 'deps/update-gufo', 'abc123'],
                               env=env, check=True)
                args = (folder / 'args').read_text().splitlines()
                self.assertEqual('--auto' in args, state != 'CLEAN')
                self.assertIn('--squash', args)
                self.assertEqual(args[args.index('--match-head-commit') + 1], 'abc123')


    def test_mergeability_race_and_failed_auto_merge(self):
        for second_state, expected_status in [('CLEAN', 0), ('BLOCKED', 7)]:
            with self.subTest(second_state=second_state), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                gh = folder / 'gh'
                gh.write_text('''#!/bin/sh
if [ "$2" = view ]; then
  if [ -f "$MARKER" ]; then echo "$SECOND_STATE"; else echo UNKNOWN; fi
else
  printf '%s\\n' "$*" >> "$CAPTURE"
  case "$*" in
    *--auto*) touch "$MARKER"; exit 7 ;;
  esac
fi
''')
                gh.chmod(0o755)
                env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}',
                           MARKER=str(folder / 'attempted'), SECOND_STATE=second_state,
                           CAPTURE=str(folder / 'args'))
                result = subprocess.run([str(ROOT / 'tools/merge-dependency-pr'), 'deps/update-gufo', 'abc123'], env=env)
                self.assertEqual(result.returncode, expected_status)
                calls = (folder / 'args').read_text().splitlines()
                self.assertEqual(len(calls), 2 if second_state == 'CLEAN' else 1)
                self.assertIn('--auto', calls[0])
                if second_state == 'CLEAN':
                    self.assertNotIn('--auto', calls[1])
                    self.assertIn('--match-head-commit abc123', calls[1])


class PublishTests(unittest.TestCase):
    def test_publication_guards(self):
        cases = [
            ('current', 'gufo-rev', '0', True),
            ('newer', 'gufo-rev', '0', False),
            ('current', 'wrong-rev', '0', False),
            ('current', 'gufo-rev', '1', False),
        ]
        for head, label, run_status, publish in cases:
            with self.subTest(head=head, label=label, run_status=run_status), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                (folder / 'flake.lock').write_text(json.dumps({'nodes': {'gufo-engine': {'locked': {'rev': 'gufo-rev'}}}}))
                (folder / 'result-gufo-runtime').touch()
                gh = folder / 'gh'
                gh.write_text('#!/bin/sh\necho "$CURRENT_HEAD"\n')
                docker = folder / 'docker'
                docker.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$CAPTURE"
case "$1" in
  image) echo "$LABEL" ;;
  run) exit "$RUN_STATUS" ;;
esac
''')
                skopeo = folder / 'skopeo'
                skopeo.write_text(f'''#!/bin/sh
case "$1" in
  copy) printf 'copy %s\\n' "$*" >> "$CAPTURE" ;;
  inspect) cat {folder / 'manifest.json'} ;;
esac
''')
                (folder / 'manifest.json').write_text(json.dumps({'layers': [{'mediaType': GZIP, 'size': 1}]}))
                gh.chmod(0o755)
                docker.chmod(0o755)
                skopeo.chmod(0o755)
                env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}',
                           CURRENT_HEAD=head, LABEL=label, RUN_STATUS=run_status,
                           CAPTURE=str(folder / 'commands'), IMAGE_PREFIX='ghcr.io/gufo-org/toolboxes',
                           TARGET='gufo-runtime', EXPECTED_REVISION='current',
                           GITHUB_REPOSITORY='gufo-org/toolboxes', GITHUB_STEP_SUMMARY=str(folder / 'summary'))
                result = subprocess.run([str(ROOT / 'tools/publish-edge')], env=env, cwd=folder,
                                        capture_output=True, text=True)
                commands = (folder / 'commands').read_text().splitlines()
                self.assertFalse([line for line in commands if line.startswith('push ')])
                pushes = [line for line in commands if line.startswith('copy ')]
                self.assertEqual(pushes, ['copy copy --retry-times 3 --dest-compress-format gzip '
                                          'docker-archive:result-gufo-runtime '
                                          'docker://ghcr.io/gufo-org/toolboxes/gufo-runtime:edge'] if publish else [])
                self.assertEqual(result.returncode == 0, label == 'gufo-rev' and run_status == '0')


GZIP = 'application/vnd.docker.image.rootfs.diff.tar.gzip'


class PushImageTests(unittest.TestCase):
    def push(self, source, tags, manifests):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for tag, manifest in manifests.items():
                (folder / tag.replace('/', '_')).write_text(json.dumps(manifest))
            (folder / 'skopeo').write_text('''#!/bin/sh
case "$1" in
  copy) printf '%s\\n' "$*" >> "$CAPTURE" ;;
  inspect) for last; do :; done; tag=${last#docker://}; cat "$MANIFESTS/$(printf '%s' "$tag" | tr / _)" ;;
esac
''')
            (folder / 'skopeo').chmod(0o755)
            env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}', CAPTURE=str(folder / 'copies'),
                       MANIFESTS=str(folder))
            result = subprocess.run([str(ROOT / 'tools/push-image'), source, *tags], env=env,
                                    capture_output=True, text=True)
            copies = (folder / 'copies').read_text().splitlines() if (folder / 'copies').exists() else []
            return result, copies

    def manifest(self, *media_types):
        return {'layers': [{'mediaType': media_type, 'size': 10} for media_type in media_types]}

    def test_pushes_gzip_once_and_copies_the_other_tags(self):
        good = self.manifest(GZIP, 'application/vnd.oci.image.layer.v1.tar+gzip')
        tags = ['r/i:1.2.3', 'r/i:1.2', 'r/i:latest']
        result, copies = self.push('docker-archive:result', tags, dict.fromkeys(tags, good))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(copies, [
            'copy --retry-times 3 --dest-compress-format gzip docker-archive:result docker://r/i:1.2.3',
            'copy --retry-times 3 docker://r/i:1.2.3 docker://r/i:1.2',
            'copy --retry-times 3 docker://r/i:1.2.3 docker://r/i:latest',
        ])

    def test_rerun_keeps_the_exact_tag(self):
        good = self.manifest(GZIP)
        tags = ['r/i:1.2.3', 'r/i:latest']
        result, copies = self.push('docker://r/i:1.2.3', tags, dict.fromkeys(tags, good))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(copies, ['copy --retry-times 3 docker://r/i:1.2.3 docker://r/i:latest'])

    def test_rejects_uncompressed_layers(self):
        for media_type in ('application/vnd.docker.image.rootfs.diff.tar',
                           'application/vnd.oci.image.layer.v1.tar',
                           'application/vnd.oci.image.layer.v1.tar+zstd'):
            with self.subTest(media_type=media_type):
                result, _ = self.push('docker-archive:result', ['r/i:edge'],
                                      {'r/i:edge': self.manifest(GZIP, media_type)})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('not gzip-compressed', result.stderr)

    def test_rejects_tags_naming_different_manifests(self):
        result, _ = self.push('docker-archive:result', ['r/i:1.2.3', 'r/i:latest'],
                              {'r/i:1.2.3': self.manifest(GZIP), 'r/i:latest': self.manifest(GZIP, GZIP)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('names manifest', result.stderr)


class WindowsRequestTests(unittest.TestCase):
    TITLE = 'Windows release v1.2.3 (toolboxes 77-2)'
    MAIN = 'a' * 40

    def run_request(self, runs, args=('v1.2.3', '77-2'), existing=(), artifacts=(), fresh=None):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'runs.json').write_text(json.dumps({'workflow_runs': runs}))
            (folder / 'existing.json').write_text(json.dumps({'workflow_runs': list(existing)}))
            (folder / 'artifacts.json').write_text(json.dumps({'artifacts': list(artifacts)}))
            # Before the dispatch the listing shows the existing runs; the
            # requested run appears from the second listing after it on.
            (folder / 'gh').write_text('''#!/bin/sh
case "$2" in
  */dispatches) printf '%s\\n' "$*" > "$CAPTURE"; exit 0 ;;
  */commits/main) echo "$MAIN" ; exit 0 ;;
  */artifacts) jq -r "$4" "$ARTIFACTS"; exit 0 ;;
esac
if [ ! -e "$CAPTURE" ]; then jq -r "$4" "$EXISTING"; exit 0; fi
count=$(cat "$COUNT" 2>/dev/null || echo 0)
echo $((count + 1)) > "$COUNT"
if [ "$count" -ge 1 ]; then jq -r "$4" "$RUNS"; else echo '{"workflow_runs": []}' | jq -r "$4"; fi
''')
            (folder / 'gh').chmod(0o755)
            capture = folder / 'dispatch'
            env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}', CAPTURE=str(capture),
                       COUNT=str(folder / 'count'), RUNS=str(folder / 'runs.json'),
                       EXISTING=str(folder / 'existing.json'), ARTIFACTS=str(folder / 'artifacts.json'),
                       MAIN=self.MAIN, WINDOWS_RUN_WAIT_SECONDS='3', WINDOWS_RUN_POLL_SECONDS='0')
            env.pop('WINDOWS_RELEASE_FRESH', None)
            if fresh is not None:
                env['WINDOWS_RELEASE_FRESH'] = fresh
            result = subprocess.run([str(ROOT / 'tools/request-windows-release'), *args], env=env,
                                    capture_output=True, text=True)
            return result, capture.read_text() if capture.exists() else ''

    def existing(self, identity, status='in_progress', conclusion=None, sha=None, title=None, attempt=1):
        return {'id': identity, 'status': status, 'conclusion': conclusion, 'run_attempt': attempt,
                'head_sha': sha or self.MAIN,
                'display_title': title or 'Windows release v1.2.3 (toolboxes 70-1)'}

    def test_finds_the_run_named_for_this_request(self):
        result, dispatch = self.run_request([
            {'id': 11, 'display_title': 'Windows release v1.2.3 (toolboxes 77-1)'},
            {'id': 12, 'display_title': 'Windows release v1.2.3'},
            {'id': 13, 'display_title': self.TITLE},
        ])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '13\n')
        self.assertIn('event_type=windows-release', dispatch)
        self.assertIn('client_payload[tag]=v1.2.3', dispatch)
        self.assertIn('client_payload[request]=77-2', dispatch)

    def test_reuses_a_running_build_of_the_tag_at_main(self):
        for status in ('queued', 'in_progress'):
            with self.subTest(status=status):
                result, dispatch = self.run_request([], existing=[self.existing(21, status)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '21\n')
                self.assertEqual(dispatch, '')

    def test_reuses_a_successful_build_with_its_zip(self):
        run = self.existing(22, 'completed', 'success', attempt=2)
        zip_artifact = {'name': 'windows-release-v1.2.3-2', 'expired': False}
        result, dispatch = self.run_request([], existing=[run], artifacts=[zip_artifact])
        self.assertEqual(result.stdout, '22\n')
        self.assertEqual(dispatch, '')
        for artifacts in ([], [dict(zip_artifact, expired=True)], [dict(zip_artifact, name='windows-release-v1.2.3-1')]):
            with self.subTest(artifacts=artifacts):
                result, dispatch = self.run_request([{'id': 13, 'display_title': self.TITLE}],
                                                    existing=[run], artifacts=artifacts)
                self.assertEqual(result.stdout, '13\n')
                self.assertIn('event_type=windows-release', dispatch)

    def test_dispatches_when_no_build_can_be_reused(self):
        for run in (self.existing(23, 'completed', 'failure'),
                    self.existing(24, 'completed', 'cancelled'),
                    self.existing(25, sha='b' * 40),
                    self.existing(26, title='Windows release v1.2.4 (toolboxes 70-1)'),
                    self.existing(27, title='Windows release v1.2.3')):
            with self.subTest(run=run['id']):
                result, dispatch = self.run_request([{'id': 13, 'display_title': self.TITLE}], existing=[run])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '13\n')
                self.assertIn('event_type=windows-release', dispatch)

    def test_fresh_request_never_reuses(self):
        result, dispatch = self.run_request([{'id': 13, 'display_title': self.TITLE}],
                                            existing=[self.existing(21)], fresh='true')
        self.assertEqual(result.stdout, '13\n')
        self.assertIn('event_type=windows-release', dispatch)

    def test_missing_run_times_out(self):
        result, dispatch = self.run_request([{'id': 11, 'display_title': 'Windows release v1.2.3 (toolboxes 77-1)'}])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('event_type=windows-release', dispatch)

    def test_rejects_bad_arguments_before_dispatching(self):
        for args in (('1.2.3', '77-2'), ('v1.2.3', '77 2'), ('v1.2.3', '"x')):
            with self.subTest(args=args):
                result, dispatch = self.run_request([], args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(dispatch, '')


class AptPublishTests(unittest.TestCase):
    SHA = 'a' * 64

    def run_publish(self, draft='false', published='', after_dispatch=None, suite=None,
                    assets='gufo_1.2.3-1_amd64.deb.sha256'):
        revision = {'forky': '1deb14'}.get(suite, '1')
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'gh').write_text('''#!/bin/sh
case "$1 $2 $7" in
  "release view isDraft") echo "$IS_DRAFT" ;;
  "release view assets") printf '%s\\n' $ASSETS ;;
  "release download"*) echo "$SHA  asset.deb" ;;
  "api "*) printf '%s\\n' "$*" >> "$CAPTURE"; touch "$DISPATCHED" ;;
esac
''')
            # Publishing serves each dispatched package: the dispatch log
            # names the asset, and the index then lists it with $AFTER.
            (folder / 'curl').write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$CAPTURE.curl"
printf 'Package: gufo\\nVersion: 1.2.2-1\\nSHA256: %s\\n\\n' "$(printf b%.0s $(seq 64))"
for package in gufo gufo-extension-sdk; do
  sha=$PUBLISHED
  if [ -e "$DISPATCHED" ] && grep -q "/${package}_" "$CAPTURE"; then sha=$AFTER; fi
  if [ -n "$sha" ]; then printf 'Package: %s\\nVersion: 1.2.3-%s\\nSHA256: %s\\n\\n' "$package" "$REVISION" "$sha"; fi
done
''')
            for tool in ('gh', 'curl'):
                (folder / tool).chmod(0o755)
            capture = folder / 'commands'
            env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}', IS_DRAFT=draft,
                       SHA=self.SHA, PUBLISHED=published, ASSETS=assets, REVISION=revision,
                       AFTER=self.SHA if after_dispatch is None else after_dispatch,
                       CAPTURE=str(capture), DISPATCHED=str(folder / 'dispatched'),
                       APT_WAIT_SECONDS='3', APT_POLL_SECONDS='0')
            argv = [str(ROOT / 'deb/publish-apt'), 'v1.2.3', *([suite] if suite else [])]
            result = subprocess.run(argv, env=env, capture_output=True, text=True)
            calls = capture.read_text().splitlines() if capture.exists() else []
            self.index_urls = (folder / 'commands.curl').read_text() if (folder / 'commands.curl').exists() else ''
            return result, calls

    def test_new_version_is_dispatched_and_awaited(self):
        result, calls = self.run_publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn('event_type=add-package', calls[0])
        self.assertIn('client_payload[url]=https://github.com/gufo-org/gufo/releases/download/'
                      'v1.2.3/gufo_1.2.3-1_amd64.deb', calls[0])
        self.assertIn(f'client_payload[sha256]={self.SHA}', calls[0])
        self.assertIn('client_payload[suite]=trixie', calls[0])

    def test_extension_sdk_is_published_after_gufo(self):
        result, calls = self.run_publish(
            assets='gufo_1.2.3-1_amd64.deb.sha256 gufo-extension-sdk_1.2.3-1_amd64.deb.sha256')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertIn('v1.2.3/gufo_1.2.3-1_amd64.deb', calls[0])
        self.assertIn('v1.2.3/gufo-extension-sdk_1.2.3-1_amd64.deb', calls[1])

    def test_forky_uses_its_revision_and_index(self):
        result, calls = self.run_publish(suite='forky', assets='gufo_1.2.3-1deb14_amd64.deb.sha256')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn('v1.2.3/gufo_1.2.3-1deb14_amd64.deb', calls[0])
        self.assertIn('client_payload[suite]=forky', calls[0])
        self.assertIn('/dists/forky/main/binary-amd64/Packages', self.index_urls)

    def test_missing_gufo_package_fails(self):
        result, calls = self.run_publish(assets='other.deb.sha256')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])

    def test_unknown_suite_fails(self):
        result, calls = self.run_publish(suite='bookworm')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])

    def test_draft_release_is_skipped(self):
        result, calls = self.run_publish(draft='true')
        self.assertEqual(result.returncode, 0)
        self.assertIn('::notice::', result.stdout)
        self.assertEqual(calls, [])

    def test_identical_version_is_not_sent_again(self):
        result, calls = self.run_publish(published=self.SHA)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, [])

    def test_changed_package_for_published_version_fails(self):
        result, calls = self.run_publish(published='c' * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('immutable', result.stderr)
        self.assertEqual(calls, [])

    def test_wrong_published_hash_or_timeout_fails(self):
        for after in ('c' * 64, ''):
            with self.subTest(after=after):
                result, calls = self.run_publish(after_dispatch=after)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
