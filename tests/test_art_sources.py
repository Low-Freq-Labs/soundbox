"""Generated source identities only; no SoundCloud or live artwork access."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from soundbox.art_sources import excluded_source, same_art_source
from soundbox.artwork import ArtCache, ArtResult
from soundbox_personal import discovery as discovery


class SourceExclusions(unittest.TestCase):
    def test_artist_catalog_batches_status_and_refreshes_policy_for_sample_images(self):
        import json
        from types import SimpleNamespace
        from desktop.app import MainWindow
        from soundbox.library import Library, Track
        with tempfile.TemporaryDirectory() as area:
            cache = ArtCache(Path(area) / 'art')
            cache.index = {
                'first': {'status': 'ok', 'src': 'https://soundcloud.com/artist'},
                'second': {'status': 'ok', 'src': 'https://soundcloud.com/artist'},
                'excluded': {'status': 'ok', 'src': 'https://soundcloud.com/blocked'},
                'cover': {'status': 'ok', 'src': 'https://soundcloud.com/artist/song'},
            }
            (cache.root / 'source-policy.json').write_text(
                json.dumps({'schema': 1, 'accounts': ['blocked']}))
            tracks = {tid: Track(tid, 'Song', 'Artist', f'file:///missing/{tid}.wav')
                      for tid in cache.index}
            host = SimpleNamespace(lib=Library(tracks, [], 'synthetic'),
                                   art_cache=cache, titles={}, overrides={})
            with patch.object(cache, 'source_exclusions', wraps=cache.source_exclusions) as policy:
                groups = MainWindow._artist_avatar_groups(host)
            self.assertEqual(groups, [('Artist', ['first', 'second'], None)])
            # One status snapshot and a separate fresh check for the sample
            # image; grouping never grants image-read or write authority.
            self.assertEqual(policy.call_count, 2)
            (cache.root / 'source-policy.json').write_text(
                json.dumps({'schema': 1, 'accounts': ['artist', 'blocked']}))
            self.assertEqual(MainWindow._artist_avatar_groups(host), [])

    def test_batch_status_uses_one_policy_snapshot_and_notices_replacement(self):
        import json
        with tempfile.TemporaryDirectory() as area:
            cache = ArtCache(Path(area) / 'art')
            cache.index = {str(i): {'status': 'ok', 'src': 'https://soundcloud.com/artist/song'}
                           for i in range(100)}
            with patch.object(cache, 'source_exclusions', wraps=cache.source_exclusions) as policy:
                self.assertEqual(set(cache.status_kinds(cache.index).values()), {'cover'})
                policy.assert_called_once()
            path = cache.root / 'source-policy.json'
            path.write_text(json.dumps({'schema': 1, 'accounts': ['artist']}))
            self.assertEqual(set(cache.status_kinds(cache.index).values()), {'blocked'})
            path.unlink()
            self.assertEqual(set(cache.status_kinds(cache.index).values()), {'cover'})
            path.symlink_to(Path(area) / 'missing')
            with self.assertRaises(ValueError):
                cache.status_kinds(cache.index)

    def test_review_source_identity_ignores_soundcloud_tracking_but_not_different_uploads(self):
        source = "https://soundcloud.com/rissrossmusic/who-is-she"
        for alias in (source + "?utm_source=api&utm_campaign=social_sharing",
                      "http://m.soundcloud.com/rissrossmusic/who-is-she/#comments",
                      "https://www.soundcloud.com/RISSROSSMUSIC/who-is-she/"):
            self.assertTrue(same_art_source(source, alias))
        for other in ("https://soundcloud.com/rissrossmusic/another-song",
                      "https://soundcloud.com/other/who-is-she",
                      "https://soundcloud.com.evil.invalid/rissrossmusic/who-is-she", ""):
            self.assertFalse(same_art_source(source, other))
        self.assertFalse(same_art_source("", ""))
        self.assertFalse(same_art_source("https://images.invalid/art?id=1", "https://images.invalid/art?id=2"))

    def test_real_unicode_edition_is_valid_and_original_other_edits_are_not(self):
        artist = "ADÉLA"
        title = "Adéla - Nicole Kidman (So Sus Edition)"
        wanted = dict(title="Ade\u0301la - Nicole Kidman (So Sus Edition)", uploader="So Sus",
                      webpage_url="https://soundcloud.com/sosusmusic/ade-la-nicole-kidman-so-sus",
                      thumbnail="https://images.invalid/so-sus.jpg")
        original = dict(title="Nicole Kidman", uploader="ADÉLA", webpage_url="https://soundcloud.com/adelajergova/nicole-kidman",
                        thumbnail="https://images.invalid/original.jpg")
        other = dict(title="ADE\u0301LA - Nicole Kidman (Chase Me Edit)", uploader="Chase Me",
                     webpage_url="https://soundcloud.com/chasemevip/nicole-kidman", thumbnail="https://images.invalid/other.jpg")
        with patch.object(discovery, "_flat_search", return_value=[original, other, wanted]), \
                patch.object(discovery, "_liked_candidates", return_value=[]):
            results = discovery.search_candidates(artist, title)
        self.assertEqual([row["uploader"] for row in results], ["So Sus"])
        self.assertEqual(results[0]["score"], 1)
        self.assertTrue(results[0]["version_upload"])

    def test_version_creator_query_is_used_when_full_title_finds_nothing(self):
        wanted = dict(title="Ade\u0301la - Nicole Kidman (So Sus Edition)", uploader="So Sus",
                      webpage_url="https://soundcloud.com/sosusmusic/edition", thumbnail="https://images.invalid/edition.jpg")
        with patch.object(discovery, "_flat_search", side_effect=lambda q,n:
                          [wanted] if q == "So Sus Nicole Kidman" else []):
            results = discovery.search_candidates("ADÉLA", "Nicole Kidman (So Sus Edition)")
        self.assertEqual(results[0]["uploader"], "So Sus")

    def test_short_song_name_and_one_collaborator_are_a_strong_match(self):
        clean = "SCHMUX x TWOPERCENT - H-O-T"
        for uploader in ("SCHMUX", "TWOPERCENT"):
            self.assertGreaterEqual(discovery._match_score(clean, "H-O-T", "SCHMUX x TWOPERCENT", "H-O-T", uploader), .8)
            self.assertLess(discovery._match_score(clean, "H-O-T", "SCHMUX x TWOPERCENT", "NOT H-O-T", uploader), .8)

    def test_alternate_account_and_title_variant_are_review_only_without_hardcoded_aliases(self):
        candidate = dict(title="Windin n' Grindin (Akon - I Wanna Love You)", uploader="Mport's Xports",
                         webpage_url="https://soundcloud.com/mports-xports/windin-n-grindin-mport-edit",
                         thumbnail="https://images.invalid/mport.jpg")
        def query(q,n):
            return [candidate] if q == "Mport Windin n Grindin" else []
        with patch.object(discovery, "_flat_search", side_effect=query), \
                patch.object(discovery, "_liked_candidates", return_value=[]):
            result = discovery.search_candidates("Mport", "Mport - Wind n' Grind (Mport Edit)")
            self.assertEqual(result[0]["uploader"], "Mport's Xports")
            self.assertTrue(result[0]["possible"])
            self.assertGreaterEqual(result[0]["score"], .65)
            self.assertIsNone(discovery.fetch_by_search("Mport", "Mport - Wind n' Grind (Mport Edit)"))
        clean = discovery._clean_search_title("Mport - Wind n' Grind (Mport Edit)")
        for uploader in ("Unrelated Artist", "Randomport Archive"):
            score, reason = discovery._review_score(clean, "Wind n' Grind", "Mport", {**candidate, "uploader":uploader})
            self.assertFalse(reason)
            self.assertLess(score, .65)
    def setUp(self):
        discovery.configure_source_exclusions(())
        self.addCleanup(discovery.configure_source_exclusions, ())

    def test_seller_names_handles_and_separator_variants(self):
        for name in ("Dubplate Dealer", "DUBPLATE SELLERS", "Dubplate_Reseller_2",
                     "Dubplate Shop", "Dubs Trading", "Dubz Store", "D U B P L A T E DEALER",
                     "Plate Selling", "PLATE SELLER", "Plate Trading", "Selling Plates"):
            with self.subTest(name=name):
                self.assertTrue(excluded_source(name))
        for handle in ("dubplatedealerfuk", "DUBPLATE-SELLER", "dubplate%20dealer", "dubplate-marketplace",
                       "plate-selling", "plate%20dealer", "plates-reseller"):
            with self.subTest(handle=handle):
                self.assertTrue(excluded_source(url=f"https://soundcloud.com/{handle}/song"))
        self.assertFalse(excluded_source("Dubplate Records", "https://soundcloud.com/real-artist/dubplate-dealer"))
        self.assertFalse(excluded_source("Dealer", "https://soundcloud.com/dealer/song"))
        self.assertFalse(excluded_source("Plate Records", "https://soundcloud.com/platerecords/dubplate-selling"))

    def _entry(self, uploader, handle, title="Artist - Song"):
        return dict(title=title, uploader=uploader,
                    webpage_url=f"https://soundcloud.com/{handle}/song",
                    uploader_url=f"https://soundcloud.com/{handle}",
                    thumbnail=f"https://images.invalid/{handle}.jpg", artists=["Artist"])

    def test_reseller_perfect_title_and_credits_never_beat_the_artist(self):
        entries = [self._entry("Plate Selling", "plate-selling"),
                   self._entry("Dubplate Dealer", "dubplatedealerfuk"),
                   self._entry("Someone else", "dubplate-seller"),
                   self._entry("Artist", "artist", title="Song")]
        with patch.object(discovery, "_flat_search", return_value=entries), \
                patch.object(discovery, "_liked_candidates", return_value=[]), \
                patch.object(discovery, "_download", return_value=(b"cover", "image/jpeg")) as download:
            candidates = discovery.search_candidates("Artist", "Artist - Song")
            self.assertEqual([c["uploader"] for c in candidates], ["Artist"])
            chosen = discovery.fetch_by_search("Artist", "Artist - Song")
            self.assertEqual(chosen.source_url, "https://soundcloud.com/artist/song")
            download.assert_called_once_with("https://images.invalid/artist.jpg")

    def test_artist_name_match_ranks_before_liked_repost(self):
        from soundbox_personal import connection
        liked = self._entry("Repost Account", "repost")
        own = self._entry("Artist", "artist", title="Song")
        with patch.object(connection, "liked_entries", return_value=(liked,)), \
                patch.object(discovery, "_flat_search", return_value=[own]):
            candidates = discovery.search_candidates("Artist", "Artist - Song")
        self.assertTrue(candidates[0]["artist_upload"])
        self.assertEqual(candidates[0]["uploader"], "Artist")
        self.assertTrue(candidates[1]["liked"])

    def test_accountable_liked_label_survives_general_search_failure(self):
        from soundbox_personal import connection
        liked = self._entry("Music Label", "label", title="Song")
        with patch.object(connection, "liked_entries", return_value=(liked,)), \
                patch.object(discovery, "_flat_search", side_effect=OSError("offline")), \
                patch.object(discovery, "_download", return_value=(b"cover", "image/jpeg")):
            result = discovery.fetch_best("Artist", "Artist - Song")
            self.assertEqual(result.source_url, liked["webpage_url"])

    def test_likes_and_artist_suggestions_also_exclude_sellers(self):
        from soundbox_personal import connection
        entry = self._entry("Dubplate Dealer", "dubplatedealerfuk")
        with patch.object(connection, "liked_entries", return_value=(entry,)), \
                patch.object(discovery, "_flat_search", return_value=[entry]), \
                patch.object(discovery, "_download") as download:
            self.assertEqual(discovery._liked_candidates("Artist", "Artist - Song"), [])
            self.assertIsNone(discovery.fetch_best("Artist", "Artist - Song"))
            self.assertIsNone(discovery.suggest_artist("Artist - Song"))
            self.assertIsNone(discovery.fetch_artist_avatar("Dubplate Dealer"))
            download.assert_not_called()

    def test_direct_urls_previews_and_full_extraction_cannot_bypass_exclusion(self):
        url = "https://soundcloud.com/dubplatedealerfuk/song"
        with patch.object(discovery, "_download") as download, \
                patch.object(discovery, "_full") as full, \
                patch.object(discovery.urllib.request.OpenerDirector, "open") as request:
            self.assertIsNone(discovery.fetch_thumb("https://images.invalid/a.jpg", url))
            self.assertIsNone(discovery.fetch_by_url(url))
            self.assertIsNone(discovery._page_og_image(url))
            self.assertIsNone(discovery._fetch_from_entry(url, 1))
            self.assertIsNone(discovery.preview_image(dict(url=url, thumb="https://images.invalid/a.jpg")))
            download.assert_not_called()
            full.assert_not_called()
            request.assert_not_called()

    def test_custom_exclusions_persist_and_guard_publication_after_network(self):
        with tempfile.TemporaryDirectory() as td:
            cache = ArtCache(Path(td) / "art")
            url = "https://soundcloud.com/other-reposter/song"
            cache.exclude_source(url)
            reopened = ArtCache(cache.root)
            self.assertEqual(reopened.source_exclusions(), ("other-reposter",))
            discovery.configure_source_exclusions(reopened.source_exclusions())
            entry = self._entry("Different display name", "other-reposter")
            with patch.object(discovery, "_flat_search", return_value=[entry]):
                self.assertEqual(discovery.search_candidates("Artist", "Artist - Song"), [])
            fetched = ArtResult(b"image", "image/jpeg", 1, url, "Song")
            self.assertFalse(cache.store_auto_if_unfetched("1", fetched))
            with self.assertRaisesRegex(ValueError, "excluded"):
                cache.store_ok("1", fetched)
            self.assertEqual(cache.index, {})
            cache.allow_source("other-reposter")
            self.assertEqual(cache.source_exclusions(), ())

    def test_excerpt_is_not_a_full_track_even_from_the_artist(self):
        for marker in ("CLIP", "Snippet", "Preview", "Teaser"):
            with self.subTest(marker=marker):
                self.assertEqual(discovery._match_score("Artist - Song", "Song", "Artist",
                    f"Artist - Song ({marker})", "Artist"), 0)

    def test_reported_artist_clip_remains_a_manual_art_option_above_seller(self):
        entries = [self._entry("Dubplate Dealer", "dubplatedealerfuk", "AD & AKIRA - U MELT! PT.2"),
                   self._entry("AD_MONSTERS", "ad-monsters", "AD & AKIRA - YOU MELT! PT.2 (CLIP)")]
        with patch.object(discovery, "_flat_search", return_value=entries), \
                patch.object(discovery, "_liked_candidates", return_value=[]):
            candidates = discovery.search_candidates("AD & AKIRA", "AD & AKIRA - U MELT! PT.2 (v2)")
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["uploader"], "AD_MONSTERS")
            self.assertTrue(candidates[0]["excerpt"])
            self.assertGreaterEqual(candidates[0]["score"], .8)
            self.assertIsNone(discovery.fetch_by_search("AD & AKIRA", "AD & AKIRA - U MELT! PT.2 (v2)"))


class LikesAndRecordingIdentity(unittest.TestCase):
    @staticmethod
    def entry(title, account="release", artist="Music Label"):
        return dict(title=title, uploader=artist, artists=[],
                    webpage_url=f"https://soundcloud.com/{account}/song",
                    thumbnail="https://images.invalid/art.jpg")

    def test_implicit_flip_requires_artist_uploader_and_edit_credit_and_is_review_only(self):
        track = self.entry("Blue Lamp - Bloom (NORTH FLIP)", "user-123", "NØRTH")
        unrelated = self.entry("Bloom", "user-456", "North Boy")
        others = [self.entry("Blue Lamp - Bloom (South Flip)", "alt", "NØRTH"),
                  self.entry("Blue Lamp - Bloom (North Flip)", "archive", "Archive"),
                  self.entry("Blue Lamp - Bloom VIP (North Flip)", "vip", "NØRTH")]
        with patch("soundbox_personal.connection.liked_entries", return_value=[track, *others]):
            lookup = discovery.prepare_liked_review(lambda: False)
            for title in ("Bloom", "Blue Lamp - Bloom"):
                result = lookup("NØRTH", title)
                self.assertEqual([c["url"] for c in result], [track["webpage_url"]])
                self.assertTrue(result[0]["possible"])
                self.assertFalse(discovery._liked_candidates("NØRTH", title))
            for title in ("Bloom VIP", "Bloom (West Flip)", "Another Artist - Bloom"):
                self.assertFalse(lookup("NØRTH", title))
            self.assertFalse(lookup("NØRTH & East", "Bloom"))
        with patch("soundbox_personal.connection.liked_entries", return_value=()), \
                patch.object(discovery, "_flat_search", side_effect=lambda q, n:
                             [track] if q.casefold() == "north bloom" else [unrelated]):
            results = discovery.search_candidates("NØRTH", "Bloom")
            self.assertEqual([c["url"] for c in results], [track["webpage_url"]])
            self.assertIsNone(discovery.fetch_by_search("NØRTH", "Bloom"))
            self.assertFalse(discovery.review_alternative("NØRTH", "Bloom",
                             "https://soundcloud.com/user-123", dict(unrelated, score=1.0)))

    def test_missing_original_on_either_side_ranks_editor_over_same_title_repost(self):
        for local, remote in (("Blue Lamp - Bloom", "Bloom (North Flip)"),
                              ("Bloom", "Blue Lamp - Bloom (North Flip)")):
            owner = self.entry(remote, "user-123", "NØRTH")
            repost = self.entry("Bloom", "repost", "Archive")
            repost["artists"] = ["NØRTH"]
            wrong = self.entry(remote, "other", "North Boy")
            with self.subTest(local=local), patch("soundbox_personal.connection.liked_entries",
                                                return_value=[repost, wrong, owner]):
                lookup = discovery.prepare_liked_review(lambda: False)
                choices = lookup("NØRTH", local)
                self.assertEqual([e["url"] for e in choices], [owner["webpage_url"], repost["webpage_url"]])
                self.assertTrue(choices[0]["version_upload"])
                self.assertTrue(choices[0]["possible"])
                self.assertLess(choices[0]["score"], discovery.MIN_CONFIDENCE)
            with patch("soundbox_personal.connection.liked_entries", return_value=()), \
                    patch.object(discovery, "_flat_search", return_value=[repost, wrong, owner]):
                results = discovery.search_candidates("NØRTH", local)
                self.assertEqual(results[0]["url"], owner["webpage_url"])
                self.assertTrue(results[0]["version_upload"])

    def test_review_indexes_trailing_original_long_credits_and_feature_with_editor(self):
        for remote in ("Bloom (North Remix) - Blue Lamp",
                       "Blue Lamp ft. Red Star, Light and Violet - Bloom (North Remix)",
                       "Bloom feat. Iris (North Remix)"):
            owner = self.entry(remote, "artist", "North")
            repost = self.entry(remote, "other", "Other")
            with self.subTest(remote=remote), patch("soundbox_personal.connection.liked_entries",
                                                 return_value=[owner, repost]):
                lookup = discovery.prepare_liked_review(lambda: False)
                results = lookup("North", "Bloom (North Remix)")
                self.assertEqual([r["url"] for r in results], [owner["webpage_url"]])
                self.assertTrue(results[0]["version_upload"])
                self.assertEqual(lookup("North", "Bloom (North Flip)"), [])
                self.assertEqual(lookup("North", "Bloom VIP (North Remix)"), [])
                self.assertEqual(lookup("North", "Room (North Remix)"), [])
                self.assertEqual(lookup("Unknown Artist", "Bloom (North Remix)"), [])
                self.assertEqual(lookup("", "Bloom (North Remix)"), [])
        self.assertFalse(discovery._same_editor_song("Other - Bloom (North Remix)",
                                                     "Bloom (North Remix) - Blue Lamp", "North"))

    def test_bare_title_retains_decorated_artist_for_review_only(self):
        track = self.entry("Bloom", "user-123", "North Music")
        with patch("soundbox_personal.connection.liked_entries", return_value=[track]):
            candidate, = discovery.prepare_liked_review(lambda: False)("North", "Bloom")
            self.assertTrue(candidate["possible"])
            self.assertTrue(discovery.review_alternative("North", "Bloom", "", candidate))
            self.assertFalse(discovery._liked_candidates("North", "Bloom"))

    def test_synced_upload_protects_against_public_alternatives_even_without_title_match(self):
        from soundbox_personal import connection
        with tempfile.TemporaryDirectory() as area:
            service = connection.SoundCloudConnection(Path(area), store=object())
            service._set_entries((self.entry("Different formatting", "label"),))
            current = "https://m.soundcloud.com/label/song?si=share"
            candidate = dict(title="Bloom", artist_upload=True, url="https://soundcloud.com/band/bloom")
            with patch.object(connection, "_active_service", return_value=service):
                allowed = discovery.review_alternative
                self.assertFalse(allowed("Band", "Bloom", current, candidate))
                self.assertTrue(allowed("Band", "Bloom", current, dict(candidate, liked=True)))
                service._set_entries(())
                self.assertTrue(allowed("Band", "Bloom", current, candidate))

    def test_index_and_automatic_choice_agree_for_reordered_credits_and_promo(self):
        entry = self.entry("Blue Lamp x Silver Kite - Twister [PREMIERE]")
        with patch("soundbox_personal.connection.liked_entries", return_value=(entry,)), \
                patch.object(discovery, "_flat_search", side_effect=AssertionError("online")), \
                patch.object(discovery, "_download", return_value=(b"test", "image/jpeg")):
            lookup = discovery.prepare_liked_review(lambda: False)
            candidates = lookup("Silver Kite, Blue Lamp", "Twister (FINAL v3)")
            self.assertEqual([c["url"] for c in candidates], [entry["webpage_url"]])
            chosen = discovery.fetch_best("Silver Kite, Blue Lamp", "Twister (FINAL v3)")
            self.assertEqual(chosen.source_url, entry["webpage_url"])
            self.assertFalse(lookup("Silver Kite, Blue Lamp", "Twister VIP"))
            self.assertFalse(lookup("Unknown Artist", "Twister"))

    def test_duplicate_credits_and_partial_credits_do_not_rescue_weak_matches(self):
        a = self.entry("Blue Lamp x Silver Kite - Twister [PREMIERE]")
        b = self.entry(a["title"], "another")
        for entries in ((a, b), (self.entry("Blue Lamp - Twister"),),
                        (self.entry("Silver Kite x Blue Lamp - Twister [CLIP]"),)):
            with self.subTest(entries=entries):
                ranked = discovery._liked_candidates("Silver Kite, Blue Lamp", "Twister", entries=entries)
                self.assertFalse(any(c["score"] >= discovery.MIN_CONFIDENCE for c in ranked))

    def test_conflicting_year_and_volume_are_rejected_for_likes_and_online(self):
        for wanted, other in (("Festival Set 2025", "Festival Set 2024"),
                              ("Series Vol. I", "Series Vol: 4"), ("Series Vol. 3", "Series Volume 2")):
            entry = self.entry(other, artist="Fixture")
            with self.subTest(wanted=wanted), patch.object(discovery, "_flat_search", return_value=[entry]), \
                    patch.object(discovery, "_download", side_effect=AssertionError("wrong version")):
                self.assertFalse(discovery._liked_candidates("Fixture", wanted, entries=[entry]))
                self.assertIsNone(discovery.fetch_by_search("Fixture", wanted))
        self.assertFalse(discovery._different_recording("Series Vol. IV", "Series Volume 4"))

    def test_artist_source_allows_collaborator_but_filters_unrelated_reupload(self):
        def allowed(handle):
            return discovery.review_alternative("RQ & XY", "Twister VIP",
                "https://soundcloud.com/rq_music/original-clip",
                dict(url=f"https://soundcloud.com/{handle}/alternate", title="Twister VIP (Clip)"))
        self.assertTrue(allowed("xydubz"))
        self.assertFalse(allowed("promoter"))
        self.assertFalse(allowed("xylophone"))

    def test_sale_terms_are_scoped_to_an_account_and_never_to_the_title(self):
        for name in ("PL8 Dealer", "PL8-SHOP", "Dubpl8s_Trading", "PL4T3S3LL3R",
                     "Music Seller", "seller_unreleased", "reselling-pl8s"):
            with self.subTest(name=name):
                self.assertTrue(excluded_source(name))
                self.assertTrue(excluded_source(url=f"https://soundcloud.com/{name}/track"))
        for name in ("Plate Records", "PL8 Archive", "Promoter", "Dubplate", "Bookseller",
                     "Independent Music", "DJ Dealer"):
            with self.subTest(name=name):
                self.assertFalse(excluded_source(name, "https://soundcloud.com/artist/pl8-seller"))

    def test_fresh_library_same_uploader_can_be_weak_or_best_depending_on_credits(self):
        track = self.entry("Long Meadow - Bloom", "open-archive", "Open Archive")
        with patch("soundbox_personal.connection.liked_entries", return_value=()), \
                patch.object(discovery, "_flat_search", return_value=[track]), \
                patch.object(discovery, "_download", return_value=(b"cover", "image/jpeg")):
            self.assertIsNone(discovery.prepare_liked_review(lambda: False))
            options = discovery.search_candidates("Long Meadow", "Long Meadow - Bloom")
            self.assertEqual([item["url"] for item in options], [track["webpage_url"]])
            for handle in ("long-meadow-official", "long-meadow_orchestra", "longmeadow-studio"):
                current = f"https://soundcloud.com/{handle}/bloom"
                self.assertFalse(discovery.review_alternative("Long Meadow", "Bloom", current, options[0]))
            current = "https://soundcloud.com/longmeadow_studio/bloom"
            self.assertTrue(discovery.review_alternative("Long Meadow", "Bloom", "", options[0]))
            credited = dict(options[0], liked=True, full_credit=True)
            self.assertTrue(discovery.review_alternative("Long Meadow", "Bloom", current, credited))
            track["title"] = "After Rain"
            chosen = discovery.fetch_best("Open Archive", "After Rain")
            self.assertEqual(chosen.source_url, track["webpage_url"])

    def test_decorated_handles_require_complete_credits_and_preserve_version_checks(self):
        current = "https://soundcloud.com/blue-lamp/track"
        def allowed(handle, recording="Festival Set 2025"):
            candidate = dict(url=f"https://soundcloud.com/{handle}/track", title=recording)
            return discovery.review_alternative("Blue Lamp & Vapor", "Festival Set 2025", current, candidate)

        for handle in ("vaporDubs", "VaporDNB", "vapor-bassmusic", "musicbyvapor",
                       "iamvapor", "itsvapormusic", "vaporUK", "djvapor", "vaporsoundz"):
            with self.subTest(handle=handle):
                self.assertTrue(allowed(handle))
                self.assertFalse(allowed(handle, "Festival Set 2024"))
        for handle in ("vapormusicarchive", "musicbyvaporizers", "vaporrecords", "vapor123",
                       "vaporwave", "itsitsvapor", "thevapor", "vapormusicbeats"):
            with self.subTest(handle=handle):
                self.assertFalse(allowed(handle))
        self.assertFalse(discovery._credit_handle("https://soundcloud.com/djinn/track", {"inn"}))
        self.assertFalse(discovery._credit_handle("https://soundcloud.com/imogen/track", {"ogen"}))

    def test_decorated_display_name_is_review_evidence_but_needs_profile_handle_support(self):
        entry = self.entry("Orbit", "unrelated", "ItsVaporMusic")
        self.assertTrue(discovery._artist_hint("Vapor", entry["uploader"]))
        entry["uploader_url"] = "https://soundcloud.com/unrelated"
        with patch.object(discovery, "_flat_search", return_value=[entry]), \
                patch.object(discovery, "_page_og_image", return_value="https://images.invalid/avatar") as page, \
                patch.object(discovery, "_download", return_value=(b"image", "image/jpeg")):
            self.assertIsNone(discovery.fetch_profile_art("Vapor"))
            page.assert_not_called()
            entry["uploader_url"] = "https://soundcloud.com/vapor"
            profile = discovery.fetch_profile_art("Vapor")
            self.assertEqual(profile.source_url, entry["uploader_url"])
            self.assertGreaterEqual(profile.confidence, .9)

    def test_liked_editor_wording_is_review_only_and_requires_matching_credits(self):
        remote = self.entry("First Light - Wildflower (North Flip)", artist="North")
        with patch("soundbox_personal.connection.liked_entries", return_value=[remote]):
            find = discovery.prepare_liked_review(lambda: False)
            for local in ("Wildflower (North Remix)", "First Light - Wildflower (North Edit)"):
                choice, = find("North", local)
                self.assertTrue(choice["possible"])
                self.assertTrue(choice["version_upload"])
                self.assertLess(choice["score"], discovery.MIN_CONFIDENCE)
                self.assertFalse(discovery._liked_candidates("North", local))
            for local in ("Other - Wildflower (North Remix)", "Wildflower (South Remix)",
                          "Wildflower (North Remix) VIP", "Wildflower (North Remix) (Live)"):
                self.assertFalse(find("North", local), local)

    def test_raw_versions_parts_and_false_uploader_do_not_survive_cleanup(self):
        title = "Wildflower Vol. III"
        for suffix in (" II", " (Extended Mix)", " (Live)", " (Instrumental)",
                       " (Reimagined by West)", " (West)(Flip)", " (Demo)"):
            entry = self.entry(title + suffix, artist="North")
            with self.subTest(suffix=suffix), patch("soundbox_personal.connection.liked_entries",
                                                    return_value=[entry]):
                self.assertFalse(discovery.prepare_liked_review(lambda: False)("North", title))
                self.assertFalse(discovery._liked_candidates("North", title))
                self.assertFalse(discovery.review_alternative("North", title, "", entry))
        entry = self.entry("Wildflower", artist="North Boy")
        with patch("soundbox_personal.connection.liked_entries", return_value=[entry]):
            self.assertFalse(discovery.prepare_liked_review(lambda: False)("North", "Wildflower"))

    def test_tiny_spelling_change_requires_exact_uploader_and_compatible_numbers(self):
        entry = self.entry("Missing You", artist="North")
        with patch("soundbox_personal.connection.liked_entries", return_value=[entry]):
            find = discovery.prepare_liked_review(lambda: False)
            self.assertTrue(find("North", "Missin U"))
            self.assertFalse(find("West", "Missin U"))
            self.assertFalse(find("North", "Missin U 2"))

    def test_editor_list_without_remix_word_needs_all_credits(self):
        entry = self.entry("East - Wildflower (North & West Remix)", artist="North")
        with patch("soundbox_personal.connection.liked_entries", return_value=[entry]):
            find = discovery.prepare_liked_review(lambda: False)
            local = "East - Wildflower (West, North)"
            self.assertTrue(find("West, North", local))
            self.assertFalse(find("North", local))
            self.assertFalse(find("West, North", "East - Wildflower (West, South)"))

    def test_liked_label_with_full_named_edit_can_challenge_public_but_not_liked_artist(self):
        title = "East - Wildflower (North Remix)"
        current = self.entry(title, "north-official", "North")
        upload = self.entry(title + " (Free Download)", "label", "Label")
        with patch("soundbox_personal.connection.liked_entries", return_value=[upload]):
            candidate, = discovery.prepare_liked_review(lambda: False)("North", title)
        with patch("soundbox_personal.connection.liked_upload", return_value=None):
            self.assertTrue(discovery.review_alternative("North", title, current["webpage_url"], candidate))
        with patch("soundbox_personal.connection.liked_upload", return_value=current):
            self.assertFalse(discovery.review_alternative("North", title, current["webpage_url"], candidate))
