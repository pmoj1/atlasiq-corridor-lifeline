import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline.mining_credentials import credential_path, save_credentials, load_credentials, public_status

KEY='sk-testcredential_value_123456789'


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'private'/'ai.json'
        self.env=patch.dict(os.environ,{},clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_private_atomic_roundtrip_and_public_results(self):
        result=save_credentials(KEY,'example-model',self.path)
        self.assertNotIn(KEY,json.dumps(result))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode),0o700)
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])
        self.assertNotIn('OPENAI_API_KEY',os.environ)
        self.assertEqual(load_credentials(self.path),{'configured':True,'model':'example-model'})
        self.assertEqual(os.environ['OPENAI_API_KEY'],KEY)
        save_credentials('sk-replacement_credential_1234','other-model',self.path)
        self.assertNotIn('sk-replacement',json.dumps(public_status()))
        self.assertEqual(load_credentials(self.path)['model'],'example-model')

    def test_environment_precedence_and_no_default_file_read(self):
        save_credentials(KEY,'saved-model',self.path)
        os.environ['OPENAI_API_KEY']='environment-only-key'
        os.environ['OPENAI_MODEL']='environment-model'
        with patch('corridor_lifeline.mining_credentials.os.open',side_effect=AssertionError('Do not read local file')):
            result=load_credentials(self.path)
        self.assertEqual(result,{'configured':True,'model':'environment-model'})
        del os.environ['OPENAI_MODEL']
        self.assertEqual(load_credentials(self.path)['model'],'saved-model')
        self.assertEqual(os.environ['OPENAI_API_KEY'],'environment-only-key')

    def test_invalid_inputs_do_not_touch_files_or_leak(self):
        for key,model in [(None,'model'),('short','model'),(KEY+'\n','model'),(KEY,'a model'),(KEY,'a'*129),(KEY,None)]:
            with self.assertRaises(ValueError) as raised: save_credentials(key,model,self.path)
            self.assertNotIn(KEY,str(raised.exception))
            self.assertFalse(self.path.exists())

    def test_insecure_corrupt_and_symlinked_files_rejected(self):
        save_credentials(KEY,'model',self.path)
        self.path.chmod(0o644)
        self.assertIn('error',load_credentials(self.path))
        self.assertNotIn('OPENAI_API_KEY',os.environ)
        self.path.chmod(0o600)
        self.path.write_text('invalid-private-json')
        result=load_credentials(self.path)
        self.assertIn('error',result)
        self.assertNotIn('invalid-private-json',json.dumps(result))
        self.path.unlink()
        other=Path(self.tmp.name)/'other'
        other.write_text('untouched')
        self.path.symlink_to(other)
        with self.assertRaises(ValueError): save_credentials(KEY,'model',self.path)
        self.assertIn('error',load_credentials(self.path))
        self.assertEqual(other.read_text(),'untouched')

    def test_private_parent_and_missing_file(self):
        self.assertFalse(load_credentials(self.path)['configured'])
        save_credentials(KEY,'model',self.path)
        self.path.parent.chmod(0o755)
        self.assertIn('error',load_credentials(self.path))

    def test_failed_replace_preserves_previous_secret(self):
        save_credentials(KEY,'model',self.path)
        original=self.path.read_bytes()
        with patch('corridor_lifeline.mining_credentials.os.replace',side_effect=OSError('private-detail')):
            with self.assertRaises(ValueError) as raised: save_credentials(KEY,'new-model',self.path)
        self.assertNotIn('private-detail',str(raised.exception))
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])

    def test_special_file_is_rejected_without_blocking(self):
        self.path.parent.mkdir(mode=0o700)
        os.mkfifo(self.path,0o600)
        self.assertIn('error',load_credentials(self.path))

    def test_default_outside_workspace(self):
        self.assertEqual(credential_path(),Path.home()/'Library'/'Application Support'/'AtlasIQ'/'ai.json')
