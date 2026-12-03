import unittest
from unittest.mock import patch

from leonida_player_tool import MatchChoices, find_recording


def recording(title, artist):
    return {"title": title, "artist": {"name": artist}, "album": {"cover_xl": "cover"}}


class MetadataSearchTests(unittest.TestCase):
    @patch("leonida_player_tool.album_details")
    @patch("leonida_player_tool.search_tracks")
    def test_every_match_review_prefers_original_and_keeps_alternatives(self, search, details):
        choices = []
        for i, name in enumerate(("Hip Hop 2000", "Country Grammar (Deluxe Edition)", "Country Grammar")):
            track = recording("Ride Wit Me", "Nelly")
            track["album"].update(id=i+1, title=name)
            choices.append(track)
        search.return_value = choices
        details.side_effect = lambda i: dict(record_type="album", release_date="2000-01-01",
                                              artist={"name": "Various Artists" if i == 1 else "Nelly"})
        with self.assertRaises(MatchChoices) as result:
            find_recording("Ride Wit Me", "Nelly", "Ride Wit Me Nelly", review_every=True)
        self.assertEqual(result.exception.choices, [choices[2], choices[0], choices[1]])

    @patch("leonida_player_tool.search_tracks")
    def test_album_rip_beats_first_compilation(self, search):
        compilation = recording("Ride Wit Me", "Nelly")
        compilation["album"]["title"] = "Hip Hop 2000"
        original = recording("Ride Wit Me", "Nelly")
        original["album"]["title"] = "Country Grammar"
        search.return_value = [compilation, original]
        raw = "07 - Nelly - Ride Wit Me - Country Grammar - 320kbps"
        self.assertIs(find_recording(raw, "", raw), original)
        self.assertIs(find_recording("Ride Wit Me", "Nelly", "Ride Wit Me Nelly", "Country Grammar"), original)

    @patch("leonida_player_tool.search_tracks")
    def test_track_number_and_feature_credit(self, search):
        title = "04 Red Cup feat T-Pain Kid Ink BoB"
        track = recording("Red Cup", "E-40")
        search.side_effect = lambda query: [track] if query == "Red Cup T-Pain" else []
        self.assertEqual(find_recording(title, "", title), track)

    @patch("leonida_player_tool.search_tracks")
    def test_ambiguous_title_does_not_pick_first_artist(self, search):
        search.return_value = [recording("Red Cup", "Other"), recording("Red Cup", "E-40")]
        with self.assertRaises(MatchChoices) as review:
            find_recording("Red Cup", "", "Red Cup")
        self.assertEqual(review.exception.choices, search.return_value)
        self.assertEqual(find_recording("Red Cup", "E-40", "Red Cup E-40")["artist"]["name"], "E-40")

    @patch("leonida_player_tool.search_tracks")
    def test_real_numeric_title_kept(self, search):
        track = recording("99 Problems", "Jay-Z")
        search.return_value = [track]
        self.assertEqual(find_recording("99 Problems", "Jay-Z", "99 Problems Jay-Z"), track)
        search.assert_called_once_with("99 Problems Jay-Z")
