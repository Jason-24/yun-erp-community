"""Exercise AI routes and storage in isolation. No provider or store is contacted."""
import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import db
from config import Config
from routes import gallery_routes
from routes.model_routes import model_bp
from services import ai_category_matcher, ai_config_service, ai_prompt_service


PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='


class AiWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mock in (
            patch.dict(os.environ, AI_PROVIDER='', DEEPSEEK_API_KEY='', QWEN_API_KEY=''),
            patch.object(db, 'DB_PATH', os.path.join(tmp.name, 'test.db')),
            patch.object(gallery_routes, 'GALLERY_DIR', tmp.name),
            patch.object(Config, 'SECRET_KEY', 'local-test-only'),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        db.init_db()
        ai_config_service.update_provider('custom', {
            'model': 'mock-chat', 'base_url': 'https://mock.invalid/v1', 'api_key': 'test-secret-only',
        })
        app = Flask(__name__)
        app.register_blueprint(model_bp, url_prefix='/api')
        app.register_blueprint(gallery_routes.gallery_bp, url_prefix='/api')
        self.client = app.test_client()

    @staticmethod
    def reply(request, text, finish='stop'):
        request.return_value.__enter__.return_value.read.return_value = json.dumps({
            'choices': [{'message': {'content': text}, 'finish_reason': finish}],
        }).encode()

    @patch('urllib.request.urlopen')
    def test_preview_matches_actual_request_and_preserves_literal_braces(self, request):
        prompts = {'title': {'system': 'For {platform} in {language}', 'user': 'Title: {text}'}}
        saved = self.client.put('/api/ai/prompts', json={'prompts': prompts})
        self.assertEqual(saved.status_code, 200)
        sample = 'Cup {language} {text} 500 ml'
        params = {'contentType': 'title', 'language': 'en'}
        preview = self.client.post('/api/ai/prompts/preview', json={**params, 'sampleText': sample})
        self.assertEqual(preview.json['data'], {'system': 'For ozon in en', 'user': 'Title: ' + sample})
        request.assert_not_called()
        self.reply(request, ' A title ')
        res = self.client.post('/api/ai/generate', json={**params, 'text': sample})
        self.assertEqual(res.json['data']['text'], 'A title')
        self.assertEqual(res.json['data']['content'], 'A title')
        body = json.loads(request.call_args.args[0].data)
        self.assertEqual({m['role']: m['content'] for m in body['messages']}, preview.json['data'])

    @patch('urllib.request.urlopen')
    def test_preview_override_disabled_template_and_targeted_reset(self, request):
        ai_prompt_service.update_prompts({
            'title': {'user': 'Stored {text}', 'enabled': False},
            'description': {'user': 'Keep {text}'},
        })
        args = {'contentType': 'title', 'sampleText': 'Cup'}
        res = self.client.post('/api/ai/prompts/preview', json={
            **args, 'enabled': True, 'user': 'Draft {text}',
        })
        self.assertEqual(res.json['data']['user'], 'Draft Cup')
        preview = self.client.post('/api/ai/prompts/preview', json=args)
        self.assertNotIn('Stored', preview.json['data']['user'])
        self.assertEqual(ai_prompt_service.get_prompts()['title']['user'], 'Stored {text}')
        for invalid in ({'type': 'title'}, {'contentTypes': []}, {'contentTypes': ['unknown']}):
            self.assertEqual(self.client.post('/api/ai/prompts/reset', json=invalid).status_code, 400)
        res = self.client.post('/api/ai/prompts/reset', json={'contentTypes': ['title']})
        prompts = res.json['data']['prompts']
        self.assertTrue(prompts['title']['isDefault'])
        self.assertEqual(prompts['description']['user'], 'Keep {text}')
        request.assert_not_called()

    @patch('urllib.request.urlopen')
    def test_custom_instructions_preserve_product_data(self, request):
        for invalid in ({'type': 'custom', 'text': 'a'}, {'type': 'unknown', 'text': 'a'},
                        {'type': 'title', 'text': 12}, {'type': 'keywords', 'text': ' '}):
            self.assertEqual(self.client.post('/api/ai/generate', json=invalid).status_code, 400)
        request.assert_not_called()
        self.reply(request, 'OK')
        res = self.client.post('/api/ai/generate', json={'type': 'custom', 'prompt': 'List specs', 'text': '500 ml'})
        self.assertEqual(res.status_code, 200)
        user = json.loads(request.call_args.args[0].data)['messages'][1]['content']
        self.assertIn('List specs', user)
        self.assertIn('500 ml', user)

    @patch('urllib.request.urlopen')
    def test_empty_truncated_and_private_provider_errors(self, request):
        for content, finish in [('  ', 'stop'), ('first part', 'length')]:
            self.reply(request, content, finish)
            res = self.client.post('/api/ai/generate', json={'type': 'translate', 'text': 'Cup'})
            self.assertEqual(res.status_code, 502)
        request.side_effect = HTTPError('https://mock.invalid', 429, 'private', {}, io.BytesIO(b'private'))
        for url, body in [('generate', {'type': 'title', 'text': 'Cup'}), ('models/test', {'provider': 'custom'})]:
            res = self.client.post('/api/ai/' + url, json=body)
            self.assertIn('限流', res.json['msg'])
            self.assertNotIn('private', res.json['msg'])

    @patch('urllib.request.urlopen')
    def test_model_test_respects_unsaved_model_but_never_forwards_a_saved_key_to_another_url(self, request):
        test = '/api/ai/models/test'
        args = {'provider': 'custom', 'model': 'new-model'}
        res = self.client.post(test, json={**args, 'base_url': 'https://other.invalid'})
        self.assertEqual(res.status_code, 400)
        request.assert_not_called()
        self.reply(request, 'ok')
        self.assertEqual(self.client.post(test, json=args).status_code, 200)
        req = request.call_args.args[0]
        self.assertEqual(json.loads(req.data)['model'], 'new-model')
        self.assertEqual(req.get_header('Authorization'), 'Bearer test-secret-only')
        self.assertEqual(ai_config_service.get_ai_config()['model'], 'mock-chat')
        self.assertNotIn(b'test-secret-only', self.client.get('/api/ai/models').data)
        self.reply(request, '  ')
        self.assertEqual(self.client.post(test, json=args).status_code, 400)

    @patch('routes.gallery_routes.requests.post')
    def test_generated_assets_are_readable_and_partial_failures_are_counted(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {'data': [{'b64_json': 'bad'}, {'b64_json': PNG}]}
        res = self.client.post('/api/ai/images/generate', json={
            'prompt': 'white background', 'size': '1024x1536', 'count': 2, 'model': 'test-image',
        })
        self.assertEqual(post.call_args.args[0], 'https://mock.invalid/v1/images/generations')
        self.assertEqual(post.call_args.kwargs['json'], {
            'model': 'test-image', 'prompt': 'white background', 'n': 2, 'size': '1024x1536',
        })
        assets = res.json['data']['assets']
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]['source'], 'ai')
        with self.client.get(assets[0]['url']) as image:
            self.assertEqual(image.data, base64.b64decode(PNG))

    @patch('routes.gallery_routes.requests.post')
    @patch('routes.gallery_routes.net_guard.open_url')
    def test_reference_is_validated_and_sent_as_a_file(self, fetch, post):
        url = '/api/ai/images/generate'
        args = {'prompt': 'New background', 'referenceUrl': 'https://example.invalid/cup.png'}
        for invalid in ({'count': 0}, {'count': 5}, {'size': 'other'}):
            self.assertEqual(self.client.post(url, json={**args, **invalid}).status_code, 400)
        fetch.assert_not_called()
        fetch.return_value = (b'<html>', 'text/html')
        self.assertEqual(self.client.post(url, json=args).status_code, 400)
        post.assert_not_called()
        data = base64.b64decode(PNG)
        fetch.return_value = (data, 'image/png')
        post.return_value.status_code = 200
        post.return_value.json.return_value = {'data': [{'url': 'https://example.invalid/result.png'}]}
        res = self.client.post(url, json=args)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(post.call_args.args[0], 'https://mock.invalid/v1/images/edits')
        self.assertEqual(post.call_args.kwargs['files']['image'][1], data)
        self.assertEqual(fetch.call_args.args[0], 'https://example.invalid/result.png')
        post.return_value.json.return_value = {'data': []}
        self.assertEqual(self.client.post(url, json=args).status_code, 502)

    @patch.object(ai_category_matcher, '_load_cached_match', return_value=None)
    @patch.object(ai_category_matcher, '_save_cached_match')
    @patch.object(ai_category_matcher, '_call_ai_api')
    def test_category_requires_a_known_pair_and_sufficient_confidence(self, call, save, _cache):
        tree = [{'category_name': 'Home', 'children': [{
            'category_name': 'Kitchen', 'description_category_id': 7,
            'children': [{'type_name': 'Cups', 'type_id': 9}, {'type_name': 'Old', 'type_id': 11, 'disabled': True}],
        }]}]
        for type_id, confidence, matched in [
            (10, 'high', False), (11, 'high', False), (9, 'low', False), ('9', 'medium', True),
        ]:
            call.return_value = json.dumps({
                'matched': True, 'description_category_id': '7', 'type_id': type_id,
                'confidence': confidence, 'label': 'made up',
                'candidates': [None, {'type_id': 55}, {'description_category_id': 7, 'type_id': '9'}],
            })
            result = ai_category_matcher.ai_match_category('Cup', tree=tree)
            self.assertEqual(result['matched'], matched)
            if not matched:
                self.assertNotIn('type_id', result)
        _cache.reset_mock()
        self.assertTrue(ai_category_matcher.ai_match_category('Cup', tree=tree, use_cache=False)['matched'])
        _cache.assert_not_called()
        save.assert_called_once()
        self.assertEqual(result['label'], 'Home > Kitchen > Cups')
        self.assertEqual([c['label'] for c in result['candidates']], ['Home > Kitchen > Cups'])
        self.assertEqual(result['type_id'], 9)
