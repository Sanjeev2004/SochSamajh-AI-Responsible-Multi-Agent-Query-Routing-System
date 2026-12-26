"""Provider contracts with isolated environments and fake SDK transport only."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        from core.config import Settings
        self.Settings = Settings

    def settings(self, **kwargs):
        return self.Settings(_env_file=None, **kwargs)

    def test_nvidia_environment_alias_and_defaults(self):
        with patch.dict(os.environ, {'LLM_PROVIDER': ' NVIDIA ', 'NVIDIA_API_KEY': 'fixture-only'}):
            s = self.settings()
        self.assertEqual((s.llm_provider, s.openai_api_key, s.openai_model, s.openai_base_url),
                         ('nvidia', 'fixture-only', 'thinkingmachines/inkling-2-small', 'https://integrate.api.nvidia.com/v1'))

    def test_explicit_nvidia_never_borrows_other_keys(self):
        s = self.settings(llm_provider='nvidia', openai_api_key='fixture-openai', groq_api_key='fixture-groq', enable_llm=True)
        self.assertIsNone(s.openai_api_key)
        from agents.base import call_llm, stream_llm
        for run in (lambda: call_llm('q', 's', s), lambda: list(stream_llm('q', 's', s))):
            with self.assertRaisesRegex(RuntimeError, 'NVIDIA_API_KEY is not configured'):
                run()

    def test_existing_auto_selection_preserved(self):
        for provider, keys in [('openai', {}), ('openai', {'nvidia_api_key':'fixture'}), ('groq', {'groq_api_key':'fixture', 'nvidia_api_key':'fixture'})]:
            self.assertEqual(self.settings(**keys).llm_provider, provider)

    def test_explicit_openai_and_groq(self):
        for provider, key, model, url in [('openai','fixture-openai','gpt-4o',None), ('groq','fixture-groq','llama-3.3-70b-versatile','https://api.groq.com/openai/v1')]:
            s = self.settings(llm_provider=provider, openai_api_key='fixture-openai', groq_api_key='fixture-groq', nvidia_api_key='fixture-nvidia')
            self.assertEqual((s.openai_api_key,s.openai_model,s.openai_base_url),(key,model,url))

    def test_overrides(self):
        s = self.settings(llm_provider='nvidia', nvidia_model='fixture-model', nvidia_base_url='https://example.invalid/v1')
        self.assertEqual((s.openai_model,s.openai_base_url),('fixture-model','https://example.invalid/v1'))

    def test_sync_and_stream_share_nvidia_client(self):
        from agents.base import call_llm, stream_llm
        s = self.settings(llm_provider='nvidia', nvidia_api_key='fixture-only', enable_llm=True)
        with patch('agents.base.OpenAI') as factory:
            client = factory.return_value
            client.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=' answer '))])
            self.assertEqual(call_llm('question','system',s), 'answer')
            factory.assert_called_with(api_key='fixture-only', timeout=20.0, max_retries=1, base_url='https://integrate.api.nvidia.com/v1')
            self.assertEqual(client.chat.completions.create.call_args.kwargs['model'], 'thinkingmachines/inkling-2-small')
            client.chat.completions.create.return_value = [SimpleNamespace(choices=[]), SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=None))]), SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='text'))])]
            self.assertEqual(list(stream_llm('question','system',s)), ['text'])
            self.assertTrue(client.chat.completions.create.call_args.kwargs['stream'])
            client.chat.completions.create.side_effect = RuntimeError('fixture transport failure')
            with self.assertRaisesRegex(RuntimeError, 'fixture transport failure'):
                call_llm('q','s',s)

    def test_disabled_mode_never_creates_client(self):
        from agents.base import call_llm
        with patch('agents.base.OpenAI') as factory:
            with self.assertRaisesRegex(RuntimeError,'disabled'):
                call_llm('q','s',self.settings(llm_provider='nvidia', nvidia_api_key='fixture'))
            factory.assert_not_called()

if __name__ == '__main__':
    unittest.main()
