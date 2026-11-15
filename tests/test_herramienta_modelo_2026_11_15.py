"""15-11-2026: «ia-asistente» falló tres pasadas con HTTP 400. La Selección pasó a Sonnet y el estilo (paso 2) a Opus,
y los dos forzaban la herramienta, cosa que Sonnet 5.5 y Opus 5.5 no admiten. Haiku sigue igual."""
import io
import unittest
import urllib.error

from src import ai_assist

BODY = {'model': 'claude-sonnet-5-5', 'max_tokens': 3000, 'tools': [{'name': 'seleccionar'}],
        'tool_choice': {'type': 'tool', 'name': 'seleccionar'}, 'messages': []}


class ForModel(unittest.TestCase):
    def test_haiku_keeps_forced_tool(self):
        b = {**BODY, 'model': 'claude-haiku-5-5'}
        self.assertIs(ai_assist.for_model(b), b)

    def test_sonnet_and_opus_use_auto_without_thinking_first(self):
        for m in ('claude-sonnet-5-5', 'claude-opus-5-5'):
            b = ai_assist.for_model({**BODY, 'model': m})
            self.assertEqual(b['tool_choice'], {'type': 'auto'})
            self.assertEqual(b['thinking'], {'type': 'between_tools'})

    def test_batch_params_for_opus_are_adapted(self):
        p = ai_assist._params('estilo2', [('k', {'titulo': 'x'})], 'claude-opus-5-5')
        self.assertEqual(p['tool_choice'], {'type': 'auto'})
        p = ai_assist._params('estilo', [('k', {'titulo': 'x'})], 'claude-haiku-5-5')
        self.assertEqual(p['tool_choice']['type'], 'tool')


class CallTool(unittest.TestCase):
    def test_second_try_after_400(self):
        seen = []
        def req(method, url, key, body, timeout=60):
            seen.append(body)
            if len(seen) == 1: raise urllib.error.HTTPError(url, 400, 'bad', {}, io.BytesIO(b'{"error":"thinking"}'))
            return {'content': [{'type': 'tool_use', 'name': 'seleccionar', 'input': {}}]}
        out = ai_assist.call_tool('k', BODY, req)
        self.assertEqual(len(seen), 2); self.assertNotIn('thinking', seen[1]); self.assertEqual(out['content'][0]['type'], 'tool_use')

    def test_other_errors_are_raised(self):
        def req(method, url, key, body, timeout=60): raise urllib.error.HTTPError(url, 401, 'no', {}, io.BytesIO(b''))
        with self.assertRaises(urllib.error.HTTPError): ai_assist.call_tool('k', BODY, req)


if __name__ == '__main__': unittest.main()
