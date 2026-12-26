"""Reviewed invented artwork truth; every provider/account/network edge is stubbed."""
from contextlib import ExitStack
from copy import deepcopy
import hashlib
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest import mock

from PIL import Image

from soundbox.art_sources import profile_source
from soundbox.artwork import ArtResult
from soundbox_personal import connection, discovery


CORPUS = Path(__file__).parent / 'fixtures' / 'artwork_truth_synthetic.json'


def generated_image(identity):
    color = tuple(hashlib.sha256(identity.encode()).digest()[:3])
    output = BytesIO()
    Image.new('RGB', (3, 3), color).save(output, 'PNG')
    return output.getvalue()


def account_handle(name):
    return 'sb-fixture-' + '-'.join(name.casefold().split())


def candidate(case_id, definition):
    identity = case_id + '-' + definition['id']
    account = account_handle(definition.get('account', definition['uploader']))
    entry = dict(title=definition['title'], uploader=definition['uploader'],
        webpage_url=f'https://soundcloud.com/{account}/{identity.casefold()}',
        uploader_url=f'https://soundcloud.com/{account}',
        thumbnail=f'https://images.invalid/{identity}.png')
    if 'artists' in definition:
        entry['artists'] = list(definition['artists'])
    return entry


class SyntheticArtworkTruth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads(CORPUS.read_bytes())

    def setUp(self):
        discovery.configure_source_exclusions(())
        self.addCleanup(discovery.configure_source_exclusions, ())

    def test_reviewed_inventory_has_twenty_six_unique_independently_labelled_cases(self):
        self.assertEqual(self.corpus['schema'], 1)
        expected = {f'Q{index:02d}' for index in range(1, 6)}
        expected |= {f'T{index:02d}' for index in range(1, 15)}
        expected |= {f'P{index:02d}' for index in range(1, 8)}
        all_cases = self.corpus['queries'] + self.corpus['scenarios']
        self.assertEqual({row['id'] for row in all_cases}, expected)
        self.assertEqual(len(all_cases), len(expected))
        for row in self.corpus['scenarios']:
            definitions = row.get('general', []) + row.get('liked', [])
            identities = [entry['id'] for entry in definitions]
            self.assertEqual(len(set(identities)), len(identities))
            self.assertIn(row['expected']['kind'], ('cover', 'profile', 'abstain'))
            self.assertNotIn('score', row['expected'])
            if row['expected']['kind'] == 'cover':
                self.assertIn(row['expected']['id'], identities)
            if row['expected']['kind'] == 'profile':
                self.assertTrue(row['track_cover_abstention'])

    def test_reviewed_query_construction_preserves_recording_and_editor_context(self):
        for row in self.corpus['queries']:
            with self.subTest(case=row['id']):
                clean, core, queries = discovery._search_queries(row['artist'], row['title'])
                self.assertEqual(clean, row['clean'])
                self.assertEqual(core, row['core'])
                self.assertGreater(len(queries), 0)
                self.assertLessEqual(len(queries), 4)
                normalized = [''.join(character.casefold() for character in query if character.isalnum())
                              for query in queries]
                self.assertEqual(len(normalized), len(set(normalized)))
                for required in row['required_queries']:
                    self.assertIn(required, queries)
                if 'first_query' in row:
                    self.assertEqual(queries[0], row['first_query'])
                for forbidden in row.get('forbidden_terms', []):
                    self.assertTrue(all(forbidden.casefold() not in query.casefold() for query in queries))

    def variants(self, original):
        yield 'baseline', deepcopy(original)
        if original.get('permutations'):
            row = deepcopy(original)
            row['general'].reverse()
            yield 'reversed-candidates', row
        if original.get('single_upload_control'):
            row = deepcopy(original)
            row['general'] = [row['general'][0]]
            row['expected'] = dict(kind='cover', id=row['general'][0]['id'])
            yield 'one-upload', row
        if original.get('duplicate_source_control'):
            row = deepcopy(original)
            row['general'] = [row['general'][0], deepcopy(row['general'][0])]
            row['expected'] = dict(kind='cover', id=row['general'][0]['id'])
            yield 'duplicate-same-source', row
        if original.get('liked_only_control'):
            row = deepcopy(original)
            row['liked'] = row.pop('general')
            yield 'liked-only-incomplete-credit', row
        if 'collaborator_control' in original:
            row = deepcopy(original)
            row['general'] = [row['collaborator_control']]
            row['expected'] = dict(kind='cover', id=row['collaborator_control']['id'])
            yield 'actual-collaborator-upload', row
            if 'reversed_collaborator_control' in original:
                reversed_row = deepcopy(row)
                reversed_row['title'] = original['reversed_collaborator_control']
                yield 'reversed-title-collaborator-general', reversed_row
                liked_row = deepcopy(reversed_row)
                liked_row['liked'] = liked_row.pop('general')
                yield 'reversed-title-collaborator-liked-only', liked_row
        if 'remove_control' in original:
            row = deepcopy(original)
            row['general'] = [entry for entry in row['general']
                              if entry['id'] != row['remove_control']['id']]
            row['expected'] = row['remove_control']['expected']
            yield 'required-candidate-absent', row
        for marker in original.get('excerpt_markers', [])[1:]:
            row = deepcopy(original)
            row['general'][0]['title'] = f'Glass Signal ({marker})'
            yield marker, row
        if original.get('seller_control'):
            row = deepcopy(original)
            row['general'][0]['account'] = 'dubplate-dealer'
            row['excluded'] = []
            yield 'seller-pattern', row

    def exercise(self, row):
        case_id = row['id']
        definitions = row.get('general', []) + row.get('liked', [])
        by_id = {entry['id']: candidate(case_id, entry) for entry in definitions}
        general = [by_id[entry['id']] for entry in row.get('general', [])]
        liked = tuple(by_id[entry['id']] for entry in row.get('liked', []))
        images = {entry['thumbnail']: generated_image(case_id + '-' + identity)
                  for identity, entry in by_id.items()}
        calls = dict(search=[], liked=[], downloads=[], avatars=[])
        discovery.configure_source_exclusions(account_handle(name) for name in row.get('excluded', []))

        def search(query, count):
            calls['search'].append((query, count))
            if row.get('general_error'):
                raise OSError(row['general_error'])
            return deepcopy(general)

        def likes():
            calls['liked'].append(True)
            return deepcopy(liked)

        def download(url):
            calls['downloads'].append(url)
            self.assertIn(url, images, 'Unexpected image boundary: no real URL may be accessed')
            return images[url], 'image/png'

        def avatar(artist, *args, **kwargs):
            calls['avatars'].append(artist)
            profile = row.get('profile')
            if profile is None or artist != profile['artist']:
                return None
            identity = case_id + '-' + profile['id']
            return ArtResult(generated_image(identity), 'image/png', 1.0,
                f'https://soundcloud.com/{account_handle(identity)}', profile['artist'] + ' (avatar)')

        with ExitStack() as patches:
            patches.enter_context(mock.patch.object(discovery, '_flat_search', search))
            patches.enter_context(mock.patch.object(connection, 'liked_entries', likes))
            patches.enter_context(mock.patch.object(discovery, '_download', download))
            patches.enter_context(mock.patch.object(discovery, 'fetch_artist_avatar', avatar))
            for name in ('_extract', '_full', '_page_og_image'):
                patches.enter_context(mock.patch.object(discovery, name,
                    side_effect=AssertionError('Unstubbed extraction/profile boundary')))
            patches.enter_context(mock.patch.object(discovery.urllib.request.OpenerDirector, 'open',
                side_effect=AssertionError('Network access is forbidden by the synthetic corpus')))
            result = discovery.fetch_best(row['artist'], row['title'])
            expected = row['expected']
            if expected['kind'] == 'abstain':
                actual = result.source_url if result is not None else None
                self.assertTrue(result is None, f'{case_id} selected unproved automatic source {actual}')
                self.assertEqual(calls['downloads'], [])
            else:
                self.assertIsNotNone(result, f'{case_id} missed its independently allowed result')
                identity = case_id + '-' + expected['id']
                self.assertEqual(result.data, generated_image(identity))
                if expected['kind'] == 'cover':
                    self.assertEqual(result.source_url, by_id[expected['id']]['webpage_url'])
                    self.assertFalse(profile_source(result.source_url))
                    self.assertEqual(calls['downloads'], [by_id[expected['id']]['thumbnail']])
                else:
                    self.assertTrue(profile_source(result.source_url))
                    self.assertEqual(result.source_url,
                        f'https://soundcloud.com/{account_handle(identity)}')
                    self.assertEqual(calls['downloads'], [])
                    self.assertTrue(row['track_cover_abstention'])
            for identity in row.get('never_download', []):
                self.assertNotIn(by_id[identity]['thumbnail'], calls['downloads'])
            if 'minimum_queries' in row:
                self.assertGreaterEqual(len(calls['search']), row['minimum_queries'])
            if row.get('no_lookup'):
                self.assertEqual(calls, dict(search=[], liked=[], downloads=[], avatars=[]))
            if 'manual' in row:
                manual = discovery.search_candidates(row['artist'], row['title'])
                by_url = {entry['url']: entry for entry in manual}
                truth = row['manual']
                if 'first' in truth:
                    self.assertEqual(manual[0]['url'], by_id[truth['first']]['webpage_url'])
                for flag in ('possible', 'excerpt'):
                    for identity in truth.get(flag, []):
                        self.assertIn(by_id[identity]['webpage_url'], by_url)
                        self.assertTrue(by_url[by_id[identity]['webpage_url']][flag])
                for identity in truth.get('absent', []):
                    self.assertNotIn(by_id[identity]['webpage_url'], by_url)

    def test_reviewed_recording_identity_matches_and_abstentions(self):
        for original in self.corpus['scenarios']:
            if not original['id'].startswith('T'):
                continue
            for variant, row in self.variants(original):
                with self.subTest(case=row['id'], variant=variant):
                    self.exercise(row)

    def test_reviewed_ranking_source_policy_and_profile_fallback(self):
        for original in self.corpus['scenarios']:
            if not original['id'].startswith('P'):
                continue
            for variant, row in self.variants(original):
                with self.subTest(case=row['id'], variant=variant):
                    self.exercise(row)
