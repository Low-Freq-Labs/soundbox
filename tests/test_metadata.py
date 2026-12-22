import unittest

from soundbox.metadata import (
    NAME, TAG, UNKNOWN, build_registry, clean_artist, derive_artist, effective_artist,
)


class TestDeriveArtist(unittest.TestCase):
    def test_delivery_versions_preserve_tag_or_prior_named_credit(self):
        cases = (
            ('Habits of My Heart (EP Version)', 'Jaymes Young', ('Jaymes Young', TAG)),
            ('KISS - I WAS MADE FOR LOVING YOU (WESH REMIX) [STREAMING VERSION]',
             'WESH', ('WESH', NAME)),
            ('SPACEMAN MACHAKI REMIX [DJ VERSION]', '', ('Unknown Artist', UNKNOWN)),
        )
        for title, tag, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(derive_artist(title, tag), expected)

    def test_delivery_words_inside_named_creators_remain_credits(self):
        for name in ('DJ Ride', 'EP & Friend', 'So Sus', 'So Sus & Eko Zu'):
            with self.subTest(name=name):
                self.assertEqual(derive_artist(f'Song ({name} Version)', 'Original'), (name, NAME))
        self.assertEqual(derive_artist('Song (So Sus Edition) [DJ VERSION]', 'Original'), ('So Sus', NAME))

    def test_named_edition_is_the_artist_for_tagged_and_untagged_imports(self):
        for tag in ("", "ADÉLA"):
            self.assertEqual(derive_artist("Adéla - Nicole Kidman (So Sus Edition)", tag), ("So Sus", NAME))
        for descriptor in ("Deluxe Edition", "Special Edition", "10th Anniversary Edition", "Original Version"):
            self.assertEqual(derive_artist(f"Song ({descriptor})", "Artist"), ("Artist", TAG))

    def test_named_editor_wins_over_original_artist_tag(self):
        self.assertEqual(
            derive_artist("Song (XOTIX flip)", "Real Artist"), ("XOTIX", NAME))

    def test_named_remixer_wins_over_original_artist_tag(self):
        self.assertEqual(
            derive_artist("DON'T CHA (WHALES REMIX)", "THE PUSSYCAT DOLLS"),
            ("WHALES", NAME),
        )

    def test_generic_transform_descriptors_do_not_override_tag(self):
        for descriptor in ("Remix", "Official Remix", "Radio Edit", "Original Mix"):
            with self.subTest(descriptor=descriptor):
                self.assertEqual(
                    derive_artist(f"Song ({descriptor})", "Real Artist"),
                    ("Real Artist", TAG),
                )

    def test_editor_flip(self):
        self.assertEqual(derive_artist("$UICIDEBOY$ - Song (XOTIX flip)", ""), ("XOTIX", NAME))

    def test_editor_remix(self):
        self.assertEqual(derive_artist("311 - Song (REALEZT remix)", ""), ("REALEZT", NAME))

    def test_nested_last_transformation_wins(self):
        # A VIP of a remix → the VIP author (most recent) is the artist.
        self.assertEqual(
            derive_artist("Song (POLKLYPZ remix)(ZEYDAX VIP)", ""), ("ZEYDAX", NAME))

    def test_editor_in_square_brackets(self):
        self.assertEqual(
            derive_artist("Princess Diana [Super Future Flip] - Ice Spice & Nicki Minaj", ""),
            ("Super Future", NAME))

    def test_multiword_editor(self):
        self.assertEqual(
            derive_artist("Ariginal (Blunts & Blondes Remix)", ""), ("Blunts & Blondes", NAME))

    def test_generic_edit_descriptor_rejected(self):
        # "Radio Edit" isn't an editor → fall back to the before-dash artist.
        self.assertEqual(derive_artist("Deadmau5 - Strobe (Radio Edit)", ""), ("Deadmau5", NAME))

    def test_original_mix_not_an_editor(self):
        self.assertEqual(derive_artist("Deadmau5 - Strobe (Original Mix)", ""), ("Deadmau5", NAME))

    def test_front_split_no_parens(self):
        self.assertEqual(
            derive_artist("NGHTMRE & Subtronics - Nuclear Bass Face (feat. Boogie T)", ""),
            ("NGHTMRE & Subtronics", NAME))

    def test_no_dash_is_unknown(self):
        self.assertEqual(derive_artist("Skrawberries", ""), ("Unknown Artist", UNKNOWN))


class TestEffectiveArtist(unittest.TestCase):
    def test_release_descriptor_changes_preserve_manual_pair_and_owned_raw_inputs(self):
        from copy import deepcopy
        from soundbox import metadata, metadata_provenance
        rows = (
            ('Habits of My Heart (EP Version)', 'Jaymes Young',
             'Habits of My Heart (EP Version)', 'Jaymes Young'),
            ('Song (WESH REMIX) [STREAMING VERSION]', 'Original',
             'Song (WESH REMIX) [STREAMING VERSION]', 'WESH'),
            ('Song (So Sus & Eko Zu Edition) FINAL_', 'Original',
             'Song (So Sus & Eko Zu Edition)', 'So Sus & Eko Zu'),
        )
        registry = metadata.freeze_registry(build_registry(
            [derive_artist(title, artist)[0] for title, artist, _, _ in rows],
            [artist for _, artist, _, _ in rows]))
        for title, artist, expected_title, expected_artist in rows:
            row = dict(local_id='1', native_id='1', uuid='unique', path='/generated.wav',
                       scope='generated', stem='generated', name=title, artist=artist)
            untouched = deepcopy(row)
            result = metadata_provenance.derive(row, origin=None, title_override=None,
                artist_override=None, info={}, context=(registry, registry), junk=None)
            self.assertEqual(result[:2], (expected_title, expected_artist))
            self.assertEqual(row, untouched)
            self.assertEqual(result[3]['provenance']['raw'], {'title': title, 'artist': artist})
            origin = {**result[3], 'native_title': result[0], 'native_artist': result[1]}
            own_row = {**row, 'name': result[0], 'artist': result[1]}
            repeated = metadata_provenance.derive(own_row, origin=origin, title_override=None,
                artist_override=None, info={}, context=(registry, registry), junk=None)
            self.assertEqual(repeated[:2], result[:2])
            self.assertEqual(repeated[3]['provenance']['raw'], result[3]['provenance']['raw'])
            chosen = metadata_provenance.derive(row, origin=None, title_override='My exact title',
                artist_override='My exact artist', info={}, context=(registry, registry), junk=None)
            self.assertEqual(chosen[:2], ('My exact title', 'My exact artist'))

    def test_named_edition_respects_manual_override_and_beats_reversed_original_artist(self):
        self.assertEqual(effective_artist("1", "Nicole Kidman (So Sus Edition)", "ADÉLA", {}), "So Sus")
        self.assertEqual(effective_artist("1", "Nicole Kidman (So Sus Edition)", "ADÉLA", {"1": "Chosen"}), "Chosen")
        registry = build_registry(["ADÉLA"], ["ADÉLA"])
        self.assertEqual(effective_artist("1", "Nicole Kidman (So Sus Edition) - ADÉLA", "ADÉLA", {}, registry=registry), "So Sus")
    def test_override_wins(self):
        self.assertEqual(
            effective_artist("42", "Song (XOTIX flip)", "Tagged", {"42": "Manual"}), "Manual")

    def test_falls_back_to_derive(self):
        self.assertEqual(effective_artist("1", "A - B", "", {}), "A")

    def test_blank_override_ignored(self):
        self.assertEqual(effective_artist("1", "A - B", "", {"1": "  "}), "A")

    def test_registry_canonicalizes_named_remixer_that_overrides_tag(self):
        registry = build_registry(["WHALES", "Whales"], ["THE PUSSYCAT DOLLS"])
        self.assertEqual(
            effective_artist(
                "1", "DON'T CHA (Whales Remix)", "THE PUSSYCAT DOLLS",
                registry=registry,
            ),
            "WHALES",
        )


class CuratedReferenceRegression(unittest.TestCase):
    """Actual corrected pairs are the oracle, including intentionally kept text."""

    def test_manual_artist_corrections_outrank_plausible_but_wrong_inference(self):
        for title, chosen in (('KEN FINAL', 'UNOWN'), ('WOMANIZER', 'WODD'),
                              ('YC - CMF (KHOLD SECRET VIP)', 'KHOLD')):
            with self.subTest(title=title):
                registry = build_registry([derive_artist(title, '')[0], chosen], [chosen])
                self.assertEqual(effective_artist('1', title, '', {'1': chosen}, registry=registry), chosen)

    def test_acknowledged_corrected_pair_does_not_replay_the_wrong_raw_split(self):
        from soundbox import metadata, metadata_provenance as provenance
        row = dict(local_id='1', native_id='1', uuid='generated', path='/generated.wav',
                   scope='generated', stem='generated', name='2THESTARS - PAPAJAY & ZUZE', artist='')
        origin = dict(scope='generated', local_id='1', native_id='1', uuid='generated', path='/generated.wav',
                      automatic='2THESTARS', native_title=row['name'], native_artist='', automatic_title='', title_shield='')
        origin = provenance.seed(origin, title=row['name'], artist='', display_artist='2THESTARS')
        origin = provenance.edit(origin, ('title', 'artist'))
        for field, value in (('title', '2THESTARS'), ('artist', 'PAPAJAY & ZUZE')):
            origin = provenance.acknowledge(origin, dict(id='a' * 32, field=field, value=value,
                curation=dict(token=origin['provenance']['edits'][field], manual=value, physical=value)))
        origin = {**origin, 'native_title': '2THESTARS', 'native_artist': 'PAPAJAY & ZUZE'}
        current = {**row, 'name': origin['native_title'], 'artist': origin['native_artist']}
        registry = metadata.freeze_registry(build_registry(['2THESTARS', 'PAPAJAY & ZUZE']))
        for cleanup in (True, False):
            result = provenance.derive(current, origin=origin, title_override=None, artist_override=None,
                info={}, context=(registry, registry), junk=None, cleanup=cleanup)
            self.assertEqual(result[:2], ('2THESTARS', 'PAPAJAY & ZUZE'))
            self.assertEqual(result[3]['provenance']['raw']['title'], row['name'])

    def test_acknowledged_kept_artist_prefix_is_not_stripped_again(self):
        from soundbox import metadata, metadata_provenance as provenance
        original = 'AVYDUBZ- THE SEARCH (V2) (FULL PLAYABLE)'
        chosen = 'AVYDUBZ - THE SEARCH'
        origin = dict(scope='generated', local_id='1', native_id='1', uuid='generated', path='/generated.wav',
                      automatic='AVYDUBZ', native_title=original, native_artist='AVYDUBZ', automatic_title='', title_shield='')
        origin = provenance.seed(origin, title=original, artist='AVYDUBZ', display_artist='AVYDUBZ')
        origin = provenance.acknowledge(origin, dict(id='b' * 32, field='title', value=chosen,
            curation=dict(token='', manual=chosen, physical=None)))
        origin = {**origin, 'native_title': chosen}
        row = {**{key: origin[key] for key in ('scope', 'local_id', 'native_id', 'uuid', 'path')},
               'stem': 'generated', 'name': chosen, 'artist': 'AVYDUBZ'}
        registry = metadata.freeze_registry(build_registry(['AVYDUBZ'], ['AVYDUBZ']))
        result = provenance.derive(row, origin=origin, title_override=None, artist_override=None,
            info={}, context=(registry, registry), junk=None)
        self.assertEqual(result[:2], (chosen, 'AVYDUBZ'))


class TestArtistRegistry(unittest.TestCase):
    def setUp(self):
        # UNOWN, ohra, DENNETT (various spellings) all seen as real artists.
        self.reg = build_registry(
            ["UNOWN", "UNOWN", "ohra", "DENNETT", "dennett", "Dennett_",
             "DENNETT x MACKAI"])

    def test_repeated_credits_keep_one_vote_per_constituent_per_track(self):
        credits = (['Alpha x Beta'] * 7 + ['ALPHA x ALPHA'] * 4 + ['BETA'] * 5
                   + ['Group & Duo'] * 6 + ['GROUP & DUO'] * 2)
        trusted = ['ALPHA', 'BETA', 'Solo'] * 30
        for rows in (iter(credits), reversed(credits)):
            registry = build_registry(rows, iter(trusted))
            self.assertEqual(registry.canonical('ALPHA'), 'Alpha')
            self.assertEqual(registry.canonical('BETA'), 'Beta')
            self.assertEqual(registry.canonical('GROUP & DUO'), 'Group & Duo')
            self.assertTrue(registry.is_trusted('solo'))
            self.assertEqual(registry.canonical('solo'), 'Solo')

    def test_clean_artist_trims_edge_junk(self):
        self.assertEqual(clean_artist("Dennett_"), "Dennett")
        self.assertEqual(clean_artist("  - Dennett ~ "), "Dennett")
        self.assertEqual(clean_artist("A$AP"), "A$AP")  # internal chars kept

    def test_dedup_casing_and_junk(self):
        for spelling in ("dennett", "DENNETT", "Dennett_", "  dennett "):
            self.assertEqual(self.reg.canonical(spelling), "DENNETT")

    def test_collab_kept_separate(self):
        self.assertEqual(self.reg.canonical("DENNETT x MACKAI"), "DENNETT x MACKAI")

    def test_rescue_unknown_from_title_with_junk(self):
        # No tag, not derivable -> rescued from a known artist named in the title.
        self.assertEqual(
            effective_artist("1", "UNOWN_ SHAMBLES", "", None, True, self.reg), "UNOWN")

    def test_rescue_does_not_match_midword(self):
        # 'ohra' inside 'XYZsohrab' must NOT smash into the artist ohra.
        self.assertEqual(
            effective_artist("1", "XYZsohrab", "", None, True, self.reg), "Unknown Artist")

    def test_derived_artist_is_canonicalized(self):
        # Editor-in-parens derives 'dennett', registry canonicalizes to 'DENNETT'.
        self.assertEqual(
            effective_artist("1", "Song (dennett flip)", "", None, True, self.reg), "DENNETT")

    def test_override_canonicalized_to_majority_spelling(self):
        # 2026-07-02 rule change (Sonny): an artist can NEVER appear under two
        # casings — even an override folds to the most-tracks spelling.
        self.assertEqual(
            effective_artist("1", "x", "", {"1": "dennett"}, True, self.reg), "DENNETT")
        # Without a registry the override still returns verbatim.
        self.assertEqual(
            effective_artist("1", "x", "", {"1": "dennett"}, True, None), "dennett")


if __name__ == "__main__":
    unittest.main()


class HyphenDerivation(unittest.TestCase):
    """Rule 3.5 — DJ hyphen styles, validated against real library shapes."""

    def _a(self, name):
        return derive_artist(name, "")[0]

    def test_hyphen_space_styles(self):
        self.assertEqual(self._a("CALCIUM- GUTTER"), "CALCIUM")
        self.assertEqual(self._a("Arbityr -Badboy (final v1)"), "Arbityr")
        self.assertEqual(self._a("DACK JANIELS & GRAVEROT- DEATH MOTH (FINAL)"),
                         "DACK JANIELS & GRAVEROT")
        self.assertEqual(self._a("63rd- Kill Zero V20"), "63rd")

    def test_underscore_styles(self):
        self.assertEqual(self._a("ABYSS_-_FEINT_MSTR_1"), "ABYSS")
        self.assertEqual(self._a("IZOLATE_X_YUREI_-_CANDY_CRUSH_v.7"), "IZOLATE X YUREI")
        self.assertEqual(self._a("KrabbeR-_DATA-DISTORTION_V4"), "KrabbeR")
        self.assertEqual(self._a("Brokaw_-_Tough_Love_Master_2"), "Brokaw")

    def test_bare_hyphen_single_token_left(self):
        self.assertEqual(self._a("Adele-Fire To the Rain (DRINKURWATER Refill)"), "Adele")
        self.assertEqual(self._a("DIGIWONK-Square 2.0"), "DIGIWONK")
        self.assertEqual(self._a("GRIMII-WIDDIM (final)"), "GRIMII")

    def test_bare_hyphen_multiword_left_bails(self):
        # Reversed "TITLE-artist" style must NOT invent an artist.
        self.assertEqual(self._a("EVERY NIGHT-BADTRIP_"), "Unknown Artist")
        self.assertEqual(self._a("Had Enough-slwmo"), "Unknown Artist")

    def test_hyphenated_artists_protected(self):
        self.assertEqual(self._a("K-NINE New Castle"), "Unknown Artist")   # K too short
        self.assertEqual(self._a("INFEKT-FEARLESS-THE-DOT-SPECIAL-V1"),
                         "Unknown Artist")                                  # multi-hyphen
        self.assertEqual(self._a("KLEED-PAPER-ROUTE"), "Unknown Artist")

    def test_version_junk_right_bails(self):
        self.assertEqual(self._a("Giving_Up-v2"), "Unknown Artist")

    def test_garbage_bails(self):
        self.assertEqual(self._a("---"), "Unknown Artist")
        self.assertEqual(self._a("JUST HANGIN AROUND (SONNY X JEZTER) 03-28-25"),
                         "Unknown Artist")

    def test_spaced_hyphen_rule_still_first(self):
        self.assertEqual(self._a("JAY-Z - 99 Problems"), "JAY-Z")


class TrustedFlip(unittest.TestCase):
    """Registry-gated reversed 'TITLE - ARTIST' flip (2026-07-02, from Sonny's
    real wrong-derivation samples). Only flips toward TRUSTED (tag/override)
    artists; derived-only names never gate."""

    def setUp(self):
        self.reg = build_registry(
            ["Some Artist"], trusted_names=["ZONDO", "WODD", "DEXTER"])

    def _a(self, title):
        return effective_artist("1", title, "", None, True, self.reg)

    def test_flip_with_junk_tail(self):
        self.assertEqual(self._a("I Wanna Rock - ZONDO final"), "ZONDO")

    def test_flip_wodd_key_bpm_format(self):
        self.assertEqual(self._a("4A - 140 - CRASH TEST - WODD"), "WODD")

    def test_flip_plain(self):
        self.assertEqual(self._a("Toma - DEXTER"), "DEXTER")

    def test_no_flip_when_right_untrusted(self):
        # Normal "Artist - Title": right side isn't a trusted artist → keep left.
        self.assertEqual(self._a("NEWGUY - Some Song"), "NEWGUY")

    def test_no_flip_when_left_trusted(self):
        # Trusted left side never flips, even if right is also trusted.
        self.assertEqual(self._a("WODD - DEXTER"), "WODD")

    def test_tag_never_flips(self):
        # A rekordbox tag is truth — origin TAG bypasses the flip entirely.
        self.assertEqual(
            effective_artist("1", "x - ZONDO", "Real Guy", None, True, self.reg),
            "Real Guy")

    def test_hyphen_style_flip(self):
        self.assertEqual(self._a("Had Enough-WODD"), "WODD")


class EditorStyleTrim(unittest.TestCase):
    def test_genre_word_trimmed_from_editor(self):
        self.assertEqual(derive_artist("My Neck (Netgate Techno Edit)", "")[0],
                         "Netgate")

    def test_reboot_keyword(self):
        self.assertEqual(derive_artist("Like A G6 (Moore Kismet Reboot)", "")[0],
                         "Moore Kismet")


class StemFallback(unittest.TestCase):
    def test_stem_rescues_unknown(self):
        reg = build_registry(["x"], trusted_names=["WODD"])
        self.assertEqual(
            effective_artist("1", "WOMANIZER", "", None, True, reg,
                             stem="WODD - WOMANIZER"), "WODD")

    def test_stem_ignored_when_title_derives(self):
        reg = build_registry(["x"])
        self.assertEqual(
            effective_artist("1", "GUY - Song", "", None, True, reg,
                             stem="somebody else - thing"), "GUY")


class NeatTitle(unittest.TestCase):
    """Redundant edge-artist stripping for display/export (2026-07-02)."""

    def _n(self, name, artist):
        from soundbox.metadata import neat_title
        return neat_title(name, artist)

    def test_leading_artist_stripped(self):
        self.assertEqual(self._n("Zero - Enter The Dragon", "Zero"),
                         "Enter The Dragon")
        self.assertEqual(self._n("ZERO- Enter The Dragon", "Zero"),
                         "Enter The Dragon")  # case + tight hyphen

    def test_trailing_artist_stripped(self):
        self.assertEqual(self._n("GARDEN - WODD", "WODD"), "GARDEN")
        self.assertEqual(self._n("Emotional Response - WODD", "WODD"),
                         "Emotional Response")

    def test_mid_title_artist_tags_survive(self):
        self.assertEqual(self._n("MEGA PUNCH WODD REMIX", "WODD"),
                         "MEGA PUNCH WODD REMIX")  # no separator at edge
        self.assertEqual(self._n("Dom Dolla - Girls (DENNETT Remix)", "DENNETT"),
                         "Dom Dolla - Girls (DENNETT Remix)")

    def test_wrong_artist_untouched(self):
        self.assertEqual(self._n("Zero - Enter The Dragon", "WODD"),
                         "Zero - Enter The Dragon")

    def test_never_leaves_nothing(self):
        # "ARTIST - ARTIST" collapses to the name once (still a valid title);
        # a bare artist-only name is left alone (stripping would empty it).
        self.assertEqual(self._n("WODD - WODD", "WODD"), "WODD")
        self.assertEqual(self._n("Zero", "Zero"), "Zero")

    def test_effective_title_override_wins(self):
        from soundbox.metadata import effective_title
        self.assertEqual(effective_title("1", "Zero - Enter The Dragon", "Zero",
                                         {"1": "My Name"}), "My Name")
        self.assertEqual(effective_title("1", "Zero - Enter The Dragon", "Zero",
                                         {}), "Enter The Dragon")

    def test_collab_edge_variants(self):
        # Exact collab string strips (regex path).
        self.assertEqual(self._n("1SEC x Strange Language - Darkness Master",
                                 "1SEC x Strange Language"), "Darkness Master")
        # Different separator in the artist field ('&' vs 'x') — set path.
        self.assertEqual(self._n("1SEC x Strange Language - Darkness Master",
                                 "1SEC & Strange Language"), "Darkness Master")
        # Reversed order.
        self.assertEqual(self._n("Strange Language x 1SEC - Darkness Master",
                                 "1SEC x Strange Language"), "Darkness Master")
        # Left side is a SUBSET of the collab (one of the two artists).
        self.assertEqual(self._n("1SEC - Darkness Master",
                                 "1SEC x Strange Language"), "Darkness Master")
        # A different artist in the segment must NOT strip.
        self.assertEqual(self._n("Zeds Dead x NGHTMRE - Frontlines",
                                 "1SEC x Strange Language"),
                         "Zeds Dead x NGHTMRE - Frontlines")


class ArtistEdgeReuse(unittest.TestCase):
    def setUp(self):
        from soundbox import metadata
        metadata._cached_artist_edges.cache_clear()
        self.addCleanup(metadata._cached_artist_edges.cache_clear)

    def test_large_repeated_artist_batches_compile_only_unique_edge_patterns(self):
        import re
        from unittest import mock
        from soundbox import metadata
        artists = [f"Artist {index}" for index in range(300)]
        re.purge()
        with mock.patch.object(re._compiler, 'compile', wraps=re._compiler.compile) as compile_pattern:
            for _ in range(4):
                for artist in artists:
                    self.assertEqual(metadata.neat_title(f'{artist} - The Song', artist), 'The Song')
        # More than512 dynamic patterns thrash Python's process-wide regex
        # cache. Real compilation must instead scale with unique artists.
        self.assertLessEqual(compile_pattern.call_count, 2 * len(artists) + 10)

    def test_artist_pattern_cache_is_bounded_and_does_not_retain_oversized_keys(self):
        from soundbox import metadata
        long_artist = 'λ' * 300
        self.assertEqual(metadata.neat_title(f'{long_artist} — Song', long_artist), 'Song')
        self.assertEqual(metadata._cached_artist_edges.cache_info().currsize, 0)
        for index in range(1100):
            artist = f'Bounded Artist {index}'
            self.assertEqual(metadata.neat_title(f'{artist} - Song', artist), 'Song')
        self.assertEqual(metadata._cached_artist_edges.cache_info().currsize, 1024)

    def test_literal_unicode_punctuation_edges_and_collaboration_policy_remain_exact(self):
        from soundbox.metadata import neat_title
        for name, artist, expected in (
            ('A$AP [Live] — Song', 'A$AP [Live]', 'Song'),
            ('ADÉLA _ Song', 'ADÉLA', 'Song'),
            ('Song : Ade\u0301la', 'Ade\u0301la', 'Song'),
            ('İSTANBUL - Song', 'istanbul', 'Song'),
            ('Artist (VIP) - Song', 'Artist', 'Artist (VIP) - Song'),
            ('B & A - Song', 'A x B', 'Song'),
            ('Song (A Remix)', 'A Remix', 'Song (A Remix)'),
        ):
            with self.subTest(name=name, artist=artist):
                self.assertEqual(neat_title(name, artist), expected)


class TidyTitle(unittest.TestCase):
    """Display-grade junk stripping (mined from Sonny's 259 title fixes)."""

    def _t(self, s):
        from soundbox.metadata import tidy_title
        return tidy_title(s)

    def test_trailing_junk_runs(self):
        self.assertEqual(self._t("ups and downs davert flip FINAL"),
                         "ups and downs davert flip")
        self.assertEqual(self._t("SILLY DUB [FINAL] 140"), "SILLY DUB")
        self.assertEqual(self._t("44 LEANIN' FINAL MASTER694 (2)"), "44 LEANIN'")
        self.assertEqual(self._t("Bartholomew Kuma 150bpm v2.3"), "Bartholomew Kuma")
        self.assertEqual(self._t("laserbeam Hostage Remix final"),
                         "laserbeam Hostage Remix")

    def test_trailing_mixdown_underscores_finish_in_one_pass(self):
        from soundbox.metadata import junk_patterns
        for title, expected in (
            ('ultimate suicide flip FINAL_', 'ultimate suicide flip'),
            ('Song FINAL___', 'Song'), ('Song MASTER694_', 'Song'),
            ('Song (Artist Remix) FINAL_', 'Song (Artist Remix)'),
        ):
            with self.subTest(title=title):
                self.assertEqual(self._t(title), expected)
                self.assertEqual(self._t(expected), expected)
        self.assertEqual(self._t('Finally Moving_'), 'Finally Moving')
        self.assertEqual(self._t('FINAL_'), 'FINAL_')
        from soundbox.metadata import tidy_title
        self.assertEqual(tidy_title('Song FINAL_', junk_patterns(['mixdown'])), 'Song FINAL')

    def test_bracketed_junk_anywhere(self):
        self.assertEqual(self._t("DESIGNER (FINAL_)"), "DESIGNER")
        self.assertEqual(self._t("R28D MASTER(FINAL)"), "R28D")
        self.assertEqual(self._t("Ewokz - Run It Up (4)"), "Ewokz - Run It Up")

    def test_leading_patterns(self):
        self.assertEqual(self._t("4A - 140 - CRASH TEST"), "CRASH TEST")

    def test_dialed_back_to_high_confidence_metadata(self):
        # Years/WIP/durations stay MANUAL; exact edge mixdown markers now drop.
        self.assertEqual(self._t("AG yonkers flip 2021"), "AG yonkers flip 2021")
        self.assertEqual(self._t("(3.40) KHOLD - CLOUT CHASER"),
                         "(3.40) KHOLD - CLOUT CHASER")
        self.assertEqual(self._t("HIDE FINAL M2"), "HIDE")
        self.assertEqual(self._t("Tough Love Mastered"), "Tough Love")

    def test_protected_real_titles(self):
        self.assertEqual(self._t("Mastermind"), "Mastermind")
        self.assertEqual(self._t("Los Master Plus - Rockstar"),
                         "Los Master Plus - Rockstar")
        self.assertEqual(self._t("DEMON MASTER (BVSTA REMIX)"),
                         "DEMON MASTER (BVSTA REMIX)")
        self.assertEqual(self._t("Pull It (KAIMEN MASTER)"),
                         "Pull It (KAIMEN MASTER)")
        self.assertEqual(self._t("Finally Moving"), "Finally Moving")
        self.assertEqual(self._t("THE SEARCH (FULL PLAYABLE)"),
                         "THE SEARCH (FULL PLAYABLE)")   # full/playable never touched
        self.assertEqual(self._t("SPECTRA [FULL]"), "SPECTRA [FULL]")
        self.assertEqual(self._t("Area 51"), "Area 51")  # mid/odd numbers stay

    def test_never_empties(self):
        self.assertEqual(self._t("FINAL"), "FINAL")
        self.assertEqual(self._t("v2"), "v2")

    def test_bpm_key_bracket_group(self):
        self.assertEqual(self._t("RIGHT NOW (FINAL) [140 BPM _ D# MINOR]"),
                         "RIGHT NOW")

    def test_consolidated_version_rule_handles_copy_and_edge_forms(self):
        self.assertEqual(self._t("TRACK v2.3 (1)"), "TRACK")
        self.assertEqual(self._t("TRACK [V3]"), "TRACK")
        self.assertEqual(self._t("TRACK {v12}"), "TRACK")
        self.assertEqual(self._t("TRACK (Remix-v4)"), "TRACK (Remix)")
        self.assertEqual(self._t("TRACK - V7 [Artist Edit]"),
                         "TRACK [Artist Edit]")
        self.assertEqual(self._t("Stormy Weather (1943)"),
                         "Stormy Weather (1943)")
        self.assertEqual(self._t("TRACK [2025]"), "TRACK [2025]")

    def test_consolidated_mixdown_rule_is_edge_scoped(self):
        self.assertEqual(self._t("TRACK FINAL V4 MASTER"), "TRACK")
        self.assertEqual(self._t("TRACK (FINAL MASTER v3)"), "TRACK")
        self.assertEqual(self._t("TRACK MASTER694 (2)"), "TRACK")
        self.assertEqual(self._t("TRACK Master 2"), "TRACK")
        self.assertEqual(self._t("TRACK MSTR V3 mp3"), "TRACK")
        self.assertEqual(self._t("TRACK (Master) wav"), "TRACK")
        self.assertEqual(self._t("TRACK MASTER-v1-16bit-41K"), "TRACK")

    def test_render_rule_is_exact_and_trailing(self):
        self.assertEqual(self._t("TRACK (320)v.1"), "TRACK")
        self.assertEqual(self._t("TRACK FINAL WAV"), "TRACK")
        self.assertEqual(self._t("TRACK (mp3)"), "TRACK")
        self.assertEqual(self._t("TRACK (16bit 44.1Khz SQ)"), "TRACK")
        self.assertEqual(self._t("16 BIT - IN THE DEATH CAR"),
                         "16 BIT - IN THE DEATH CAR")

    def test_consolidated_bpm_key_rule_covers_position_and_spelling(self):
        self.assertEqual(self._t("4A - 140 - TRACK"), "TRACK")
        self.assertEqual(self._t("145 - 2A - TRACK"), "TRACK")
        self.assertEqual(self._t("TRACK 142bpm"), "TRACK")
        self.assertEqual(self._t("TRACK {140/150 BPM}"), "TRACK")
        self.assertEqual(self._t("TRACK [4A]"), "TRACK")
        self.assertEqual(self._t("TRACK (140)"), "TRACK")
        self.assertEqual(self._t("TRACK 140 4A"), "TRACK")

    def test_junk_list_is_customizable(self):
        from soundbox.metadata import tidy_title
        # user adds a plain word → safe end/bracket semantics
        self.assertEqual(tidy_title("BANGER promo", ["promo"]), "BANGER")
        self.assertEqual(tidy_title("BANGER (PROMO)", ["promo"]), "BANGER")
        self.assertEqual(tidy_title("promo tape mix", ["promo"]),
                         "promo tape mix")  # never mid/leading
        # user deletes everything → nothing is ever dropped
        self.assertEqual(tidy_title("SILLY DUB [FINAL] 140 v2", []),
                         "SILLY DUB [FINAL] 140 v2")
        # raw regex entries work; invalid regex is skipped, never crashes
        self.assertEqual(tidy_title("TRACK xx123", [r"x{2}\d+"]), "TRACK")
        self.assertEqual(tidy_title("TRACK ok", ["([bad"]), "TRACK ok")

    def test_exact_plain_bracket_entry_drops_the_whole_tag(self):
        from soundbox.metadata import tidy_title
        # This common UI entry is an exact literal tag, not a regex group that
        # removes only its words and leaves a visible trailing ().
        pattern = r"(Original Mix)"
        self.assertEqual(tidy_title("LOUD (Original Mix)", [pattern]), "LOUD")
        self.assertEqual(
            tidy_title("Let It Go (feat. Micah Martin) (Original Mix)", [pattern]),
            "Let It Go (feat. Micah Martin)",
        )
        self.assertEqual(tidy_title("LOUD Original Mix", [pattern]),
                         "LOUD Original Mix")
        self.assertEqual(tidy_title("LOUD [Original Mix]", [pattern]),
                         "LOUD [Original Mix]")
        self.assertEqual(tidy_title("LOUD {Original Mix}", [pattern]),
                         "LOUD {Original Mix}")
        self.assertEqual(tidy_title("LOUD (My Original Mix)", [pattern]),
                         "LOUD (My Original Mix)")
        self.assertEqual(tidy_title("LOUD (Original Mix Extended)", [pattern]),
                         "LOUD (Original Mix Extended)")
        self.assertEqual(tidy_title("LOUD (Original Mix_)", [pattern]),
                         "LOUD (Original Mix_)")
        self.assertEqual(tidy_title("LOUD ()", [pattern]), "LOUD ()")

    def test_plain_custom_entry_requires_an_exact_unit(self):
        from soundbox.metadata import tidy_title
        pattern = "Original Mix"
        self.assertEqual(tidy_title("LOUD Original Mix", [pattern]), "LOUD")
        self.assertEqual(tidy_title("LOUD (Original Mix)", [pattern]), "LOUD")
        self.assertEqual(tidy_title("LOUD [Original Mix]", [pattern]), "LOUD")
        self.assertEqual(tidy_title("LOUD {Original Mix}", [pattern]), "LOUD")
        self.assertEqual(tidy_title("LOUD (Original Mix Extended)", [pattern]),
                         "LOUD (Original Mix Extended)")
        self.assertEqual(tidy_title("LOUD (Original Mix_)", [pattern]),
                         "LOUD (Original Mix_)")
        self.assertEqual(tidy_title("LOUD (Original Mix]", [pattern]),
                         "LOUD (Original Mix]")

    def test_curly_custom_tag_is_also_an_exact_literal(self):
        from soundbox.metadata import tidy_title
        self.assertEqual(tidy_title("LOUD {Original Mix}", ["{Original Mix}"]),
                         "LOUD")
        self.assertEqual(tidy_title("LOUD (Original Mix)", ["{Original Mix}"]),
                         "LOUD (Original Mix)")

    def test_defaults_visible_and_used_when_none(self):
        from soundbox.metadata import (
            BUILTIN_TITLE_RULES, DEFAULT_TITLE_JUNK, tidy_title,
        )
        self.assertEqual(len(DEFAULT_TITLE_JUNK), len(BUILTIN_TITLE_RULES))
        self.assertEqual(tidy_title("GUTTER FINAL v2", None), "GUTTER")
        self.assertEqual(tidy_title("GUTTER FINAL v2", list(DEFAULT_TITLE_JUNK)),
                         "GUTTER")

    def test_original_mix_default_toggle_owns_legacy_custom_copy(self):
        from soundbox.metadata import BUILTIN_TITLE_RULES, junk_patterns, tidy_title
        self.assertEqual([name for _rid, name, _pattern in BUILTIN_TITLE_RULES], [
            "Mixdown Label", "Copy / Version tags", "BPM / Key tags", "Render / File tags",
            'Drop "(Original Mix)"'])
        self.assertEqual(tidy_title("LOUD (Original Mix)"), "LOUD")
        self.assertEqual(tidy_title("LOUD (Original Mix)", junk_patterns(["drop"], ["(Original Mix)"])),
                         "LOUD (Original Mix)")
        self.assertEqual(tidy_title("LOUD (Original Mix Extended)"), "LOUD (Original Mix Extended)")

    def test_legacy_disabled_rule_ids_migrate_conservatively(self):
        from soundbox.metadata import normalize_title_rules_off
        self.assertEqual(normalize_title_rules_off(["final"]), ["mixdown"])
        self.assertEqual(normalize_title_rules_off(["verbrack"]), ["version"])
        self.assertEqual(normalize_title_rules_off(["bpmword"]), ["bpmkey"])


class ArtistAliases(unittest.TestCase):
    """User merges: 'unownn' → 'UNOWN' can never appear as its own artist."""

    def setUp(self):
        self.reg = build_registry(
            ["UNOWN", "UNOWN", "unownn"], trusted_names=["UNOWN"],
            aliases={"unownn": "UNOWN"})

    def test_alias_canonicalizes_everywhere(self):
        self.assertEqual(self.reg.canonical("unownn"), "UNOWN")
        self.assertEqual(self.reg.canonical("UNOWNN"), "UNOWN")
        # tag / derived / override all flow through canonical()
        self.assertEqual(effective_artist("1", "x", "unownn", None, True, self.reg),
                         "UNOWN")
        self.assertEqual(effective_artist("1", "x", "", {"1": "unownn"}, True,
                                          self.reg), "UNOWN")

    def test_alias_text_in_title_rescues_to_target(self):
        self.assertEqual(effective_artist("1", "unownn- sickbeat", "", None, True,
                                          self.reg), "UNOWN")

    def test_alias_inherits_trust(self):
        self.assertTrue(self.reg.is_trusted("unownn"))

    def test_names_lists_canonicals_only(self):
        self.assertIn("UNOWN", self.reg.names())
        self.assertNotIn("unownn", self.reg.names())

    def test_long_chains_reach_the_same_terminal_before_and_after_native_readback(self):
        aliases={f'Artist {i:04d}':f'Artist {i+1:04d}' for i in range(1500)}
        for items in (list(aliases.items()),list(reversed(aliases.items()))):
            reg=build_registry(['Artist 0000'],trusted_names=['Artist 1500'],aliases=dict(items))
            self.assertEqual(reg.canonical('Artist 0000'),'Artist 1500')
            self.assertTrue(reg.is_trusted('Artist 0000'))
            reread=build_registry([reg.canonical('Artist 0000')],aliases=dict(items))
            self.assertEqual(reread.canonical(reg.canonical('Artist 0000')),'Artist 1500')

    def test_legacy_cycles_have_a_stable_spelling_and_upstream_fixed_point(self):
        aliases={'Alpha':'Beta','Beta':'Gamma','Gamma':'Alpha','Outside':'Beta'}
        for items in (list(aliases.items()),list(reversed(aliases.items()))):
            reg=build_registry(['Alpha','ALPHA','ALPHA','Gamma'],trusted_names=['Beta'],aliases=dict(items))
            for name in aliases:
                self.assertEqual(reg.canonical(name),'ALPHA');self.assertTrue(reg.is_trusted(name))
            reread=build_registry(['ALPHA'],aliases=dict(items))
            self.assertEqual(reread.canonical('ALPHA'),'ALPHA')

    def test_folded_conflicts_and_unseen_terminal_spelling_do_not_depend_on_json_order(self):
        aliases={'Alias':'Zeta','ALIAS':'Beta','Other':'BETA'}
        for items in (list(aliases.items()),list(reversed(aliases.items()))):
            reg=build_registry(['Alias'],aliases=dict(items))
            self.assertEqual(reg.canonical('Alias'),reg.canonical('Other'))
            self.assertEqual(reg.canonical('Alias'),'BETA')
            self.assertEqual(reg.canonical(reg.canonical('Alias')),'BETA')

    def test_trust_is_inherited_through_an_intermediate_without_trusting_its_terminal(self):
        reg=build_registry(['Alpha','Beta','Gamma'],trusted_names=['Beta'],aliases={'Alpha':'Beta','Beta':'Gamma'})
        self.assertTrue(reg.is_trusted('Alpha'));self.assertTrue(reg.is_trusted('Beta'))
        self.assertFalse(reg.is_trusted('Gamma'));self.assertEqual(reg.canonical('Alpha'),'Gamma')


class SuggestMerges(unittest.TestCase):
    @staticmethod
    def exhaustive(counts, threshold):
        """Small all-pairs oracle, independent of candidate indexing/reuse."""
        from difflib import SequenceMatcher
        from itertools import combinations
        from soundbox.metadata import UNKNOWN_ARTIST
        import re
        names=[]
        for name in counts:
            normalized=re.sub('[^a-z0-9]','',name.casefold())
            if name and name != UNKNOWN_ARTIST and len(normalized)>=4:names.append((name,normalized))
        pairs=[]
        for (a,na),(b,nb) in combinations(names,2):
            if abs(len(na)-len(nb))>3:continue
            ratio=SequenceMatcher(None,na,nb).ratio()
            if ratio<threshold:continue
            variant,target=(a,b) if counts[a]<=counts[b] else (b,a)
            pairs.append((variant,target,round(ratio,2)))
        pairs.sort(key=lambda row:(-row[2],-counts[row[1]]))
        seen=set();result=[]
        for row in pairs:
            if row[0] not in seen:seen.add(row[0]);result.append(row)
        return result

    def test_candidate_reuse_matches_exhaustive_ordered_results(self):
        import random
        from soundbox.metadata import suggest_merges
        rng=random.Random(157)
        for _ in range(100):
            roots=[''.join(rng.choices('abcdef0123',k=rng.randrange(4,16))) for _ in range(12)]
            names=[]
            for root in roots:
                names.extend((root,root.upper()+'!',root[:-1]+rng.choice('abcdef')))
            rng.shuffle(names)
            counts={name:rng.randrange(1,5) for name in names}
            for threshold in (0,.5,.85,1,1.01):
                self.assertEqual(suggest_merges(counts,threshold),self.exhaustive(counts,threshold))

    def test_original_pair_direction_and_autojunk_are_preserved(self):
        from soundbox.metadata import suggest_merges
        counts={'ab'*105+'c':3,'ba'*105+'c':3,'ab'*105+'d':10,
                'YÉS- CHEF':1,'YES_CHEF':1,'yes chef!':1,'yeschef2':4}
        for threshold in (.1,.85,1):
            self.assertEqual(suggest_merges(counts,threshold),self.exhaustive(counts,threshold))

    def test_matcher_index_is_constructed_once_per_name(self):
        import difflib
        from unittest import mock
        from soundbox.metadata import suggest_merges
        counts={f'artist{i:04}':i%5+1 for i in range(300)}
        with mock.patch('difflib.SequenceMatcher',wraps=difflib.SequenceMatcher) as matcher:
            result=suggest_merges(counts)
        self.assertTrue(result)
        self.assertEqual(matcher.call_count,len(counts))

    def test_upper_bound_avoids_scoring_pairs_that_cannot_change_the_suggestion(self):
        import difflib
        from unittest import mock
        from soundbox.metadata import suggest_merges
        class Counted(difflib.SequenceMatcher):
            scored=0
            def ratio(self):
                type(self).scored+=1
                return super().ratio()
        counts={'artist'+'!'*i:1 for i in range(300)}
        with mock.patch('difflib.SequenceMatcher',Counted):result=suggest_merges(counts)
        self.assertEqual(result,self.exhaustive(counts,.85))
        self.assertLessEqual(Counted.scored,len(counts))

    def test_typo_variant_merges_toward_more_tracks(self):
        from soundbox.metadata import suggest_merges
        out = suggest_merges({"UNOWN": 41, "unownn": 3, "DENNETT": 20})
        self.assertEqual([(v, t) for v, t, _ in out], [("unownn", "UNOWN")])

    def test_distinct_names_and_collabs_not_suggested(self):
        from soundbox.metadata import suggest_merges
        out = suggest_merges({"UNOWN": 41, "UNOWN x SHEM": 2,
                              "Kruzie": 5, "SAKURO": 9})
        self.assertEqual(out, [])

    def test_punctuation_variants_merge(self):
        from soundbox.metadata import suggest_merges
        out = suggest_merges({"A$AP TWELVYY": 2, "ASAP TWELVYY": 6})
        self.assertEqual([(v, t) for v, t, _ in out],
                         [("A$AP TWELVYY", "ASAP TWELVYY")])

    def test_one_suggestion_per_variant(self):
        from soundbox.metadata import suggest_merges
        out = suggest_merges({"yeschef": 1, "YES CHEF": 4, "YESCHEF!": 1})
        variants = [v for v, _t, _r in out]
        self.assertEqual(len(variants), len(set(variants)))

    def test_alias_chains_resolve(self):
        reg = build_registry(["YES CHEF"] * 4,
                             aliases={"yeschef": "YESCHEF!", "YESCHEF!": "YES CHEF"})
        self.assertEqual(reg.canonical("yeschef"), "YES CHEF")
        self.assertEqual(reg.canonical("YESCHEF!"), "YES CHEF")
