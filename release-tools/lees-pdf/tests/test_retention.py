import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('retention', Path(__file__).resolve().parents[1] / 'retention.py')
retention = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retention)


class RetentionTests(unittest.TestCase):
    def test_only_previous_pdf_version_is_selected(self):
        keys = ['lees-pdf/releases/0.1.0/lees-pdf-0.1.0-windows-x86_64-setup.exe',
                'lees-pdf/releases/0.1.0/SHA256SUMS',
                'lees-pdf/releases/0.1.1/release-manifest.json',
                'latest-lees-pdf.json', 'LeesEmby_1.0.0_x64-setup.exe',
                'lees-mail/releases/0.1.0/LeesMail.exe']
        self.assertEqual(retention.old_assets(keys, '0.1.1'), sorted(keys[:2]))

    def test_cos_prefix_is_exact(self):
        selected = 'releases/lees-pdf/releases/0.1.0/SHA256SUMS'
        self.assertEqual(retention.old_assets([selected, 'other/lees-pdf/releases/0.1.0/SHA256SUMS'], '0.1.1', 'releases'), [selected])

    def test_pdf_release_root_marker_is_preserved(self):
        root = 'downloads/lees-pdf/releases/'
        old = root + '1.0.7/SHA256SUMS'
        current = root + '1.0.8/SHA256SUMS'
        self.assertEqual(retention.old_assets([root, old, current], '1.0.8', 'downloads'), [old])

    def test_newer_release_stops_cleanup(self):
        with self.assertRaises(RuntimeError):
            retention.old_assets(['lees-pdf/releases/0.2.0/SHA256SUMS'], '0.1.1')

    def test_unknown_and_traversal_keys_stop_cleanup(self):
        for key in ['lees-pdf/releases/0.1.0/user.pdf', 'lees-pdf/releases/../SHA256SUMS', 'lees-pdf/releases/0.1.0/sub/lees-pdf-package.exe']:
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                retention.old_assets([key], '0.1.1')

    def test_only_exact_release_names_and_matching_versions_are_selected(self):
        root = "lees-pdf/releases/0.1.7/"
        names = ["lees-pdf-0.1.7-windows-x86_64-publisher.cer",
                 "lees-pdf-0.1.7-darwin-aarch64.app.tar.gz",
                 "release-notes.txt", ""]
        keys = [root + name for name in names]
        self.assertEqual(retention.old_assets(keys, "1.0.8"), sorted(keys))
        for name in ("lees-pdf-0.1.7-user.pdf", "lees-pdf-1.0.6-windows-x86_64-setup.exe"):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                retention.old_assets([root + name], "1.0.8")

    def test_current_release_must_be_present_in_each_complete_inventory(self):
        current = "lees-pdf/releases/1.0.8/release-manifest.json"
        old = "lees-pdf/releases/1.0.7/SHA256SUMS"
        self.assertEqual(retention.inventory([old, current], "1.0.8", "", {current}), [old])
        with self.assertRaisesRegex(RuntimeError, "Current PDF release"):
            retention.inventory([old], "1.0.8", "", {current})

    def test_cos_pagination_preserves_the_pdf_prefix(self):
        calls = []
        class Client:
            def list_objects(self, **arguments):
                calls.append(arguments)
                if arguments['Marker'] == '':
                    return {'Contents': [{'Key': 'a'}], 'IsTruncated': True, 'NextMarker': 'next'}
                return {'Contents': [{'Key': 'b'}], 'IsTruncated': False}
        self.assertEqual(retention.cos_keys(Client(), 'bucket', 'lees-pdf/releases/'), ['a', 'b'])
        self.assertTrue(all(call['Prefix'] == 'lees-pdf/releases/' for call in calls))

    def test_invalid_cos_cursor_stops_cleanup(self):
        class Client:
            def list_objects(self, **arguments):
                return {'IsTruncated': True}
        with self.assertRaises(RuntimeError):
            retention.cos_keys(Client(), 'bucket', 'lees-pdf/releases/')


    def test_r2_pagination_preserves_the_pdf_prefix(self):
        calls = []
        def fake_api(method, path, arguments):
            calls.append((method, path, dict(arguments)))
            if 'cursor' not in arguments:
                return {'result': [{'key': 'a'}], 'result_info': {'is_truncated': True, 'cursor': 'next'}}
            return {'result': [{'key': 'b'}], 'result_info': {'is_truncated': False}}
        with patch.object(retention, 'api', fake_api):
            self.assertEqual(retention.r2_keys('/objects'), ['a', 'b'])
        self.assertEqual(calls[1][2]['cursor'], 'next')
        self.assertTrue(all(call[2]['prefix'] == 'lees-pdf/releases/' for call in calls))

    def test_invalid_r2_cursor_stops_cleanup(self):
        with patch.object(retention, 'api', return_value={'result_info': {'is_truncated': True}}):
            with self.assertRaises(RuntimeError):
                retention.r2_keys('/objects')

    def test_prune_checks_both_complete_plans_and_pointers_before_deleting(self):
        required = 'lees-pdf/releases/1.0.8/release-manifest.json'
        old = 'lees-pdf/releases/1.0.7/SHA256SUMS'
        cos_old = 'downloads/' + old
        cos_current = 'downloads/' + required
        env = {'TENCENT_COS_REGION': 'test', 'TENCENT_COS_SECRET_ID': 'synthetic-id',
               'TENCENT_COS_SECRET_KEY': 'synthetic-key', 'TENCENT_COS_BUCKET': 'cos-test',
               'CF_ACCOUNT_ID': 'test-account', 'R2_BUCKET': 'r2-test'}
        for make_r2_invalid, change_pointer in ((False, False), (True, False), (False, True)):
            with self.subTest(make_r2_invalid=make_r2_invalid, change_pointer=change_pointer):
                events = []
                client = Mock()
                client.delete_object.side_effect = lambda **kwargs: events.append(('delete-cos', kwargs['Key']))
                sdk = Mock()
                sdk.CosS3Client.return_value = client

                def list_cos(*args):
                    events.append(('list', 'cos'))
                    return [cos_current] if ('delete-cos', cos_old) in events else [cos_current, cos_old]

                def list_r2(*args):
                    events.append(('list', 'r2'))
                    if make_r2_invalid:
                        return [old]
                    return [required] if ('delete-r2', old) in events else [required, old]

                def r2_call(method, path):
                    self.assertEqual(method, 'DELETE')
                    self.assertTrue(path.endswith('/lees-pdf%2Freleases%2F1.0.7%2FSHA256SUMS'))
                    events.append(('delete-r2', old))

                def check_pointers():
                    events.append(('verify', 'pointers'))
                    if change_pointer:
                        raise RuntimeError('Pointers changed')

                with patch.dict(sys.modules, {'qcloud_cos': sdk}), patch.dict(os.environ, env), \
                     patch.object(retention, 'cos_keys', side_effect=list_cos), \
                     patch.object(retention, 'r2_keys', side_effect=list_r2), \
                     patch.object(retention, 'api', side_effect=r2_call):
                    args = ('1.0.8', 'https://example.invalid/downloads/', {required}, check_pointers)
                    if make_r2_invalid or change_pointer:
                        with self.assertRaises(RuntimeError):
                            retention.prune(*args)
                        self.assertFalse(any(event.startswith('delete') for event, _ in events))
                    else:
                        retention.prune(*args)
                        self.assertEqual(events, [('list', 'cos'), ('list', 'r2'), ('verify', 'pointers'),
                                                  ('delete-cos', cos_old), ('verify', 'pointers'), ('delete-r2', old),
                                                  ('list', 'cos'), ('list', 'r2')])

if __name__ == '__main__':
    unittest.main()
