import pytest

from music_recap.aggregate import PlayRecord, aggregate


def rec(artist, album, track, plays=1, ts=0, tid=""):
    return PlayRecord(artist, album, track, plays, ts, track_id=tid)


def test_sum_plays_and_distinct_tracks():
    stats = aggregate(
        [
            rec("Radiohead", "In Rainbows", "Nude", 3, 100),
            rec("Radiohead", "In Rainbows", "Reckoner", 2, 200),
            rec("Radiohead", "In Rainbows", "Nude", 1, 50),
        ]
    )
    assert len(stats) == 1
    s = stats[0]
    assert (s.plays, s.tracks, s.last_played) == (6, 2, 200)


def test_tracks_without_album_are_dropped():
    stats = aggregate([rec("X", "", "a", 5), rec("X", "   ", "b", 5), rec("X", "Y", "c", 1)])
    assert [s.album for s in stats] == ["Y"]


def test_zero_plays_dropped():
    assert aggregate([rec("X", "Y", "a", 0)]) == []


def test_spelling_variants_merged_display_most_common():
    stats = aggregate(
        [
            rec("Lorde", "Solar Power", "a", 2),
            rec("lorde", "Solar Power (Deluxe Edition)", "b", 5),
            rec("Lorde ", "solar power", "c", 1),
        ]
    )
    assert len(stats) == 1
    assert stats[0].plays == 8
    assert stats[0].album == "Solar Power (Deluxe Edition)"
    assert stats[0].artist == "lorde"


def test_ordering_by_plays():
    stats = aggregate([rec("A", "a", "t", 1), rec("B", "b", "t", 3), rec("C", "c", "t", 2)])
    assert [s.artist for s in stats] == ["B", "C", "A"]


def test_tie_broken_by_most_recent_play():
    stats = aggregate(
        [rec("Old", "x", "t", 4, ts=1000), rec("New", "y", "t", 4, ts=2000), rec("Mid", "z", "t", 4, ts=1500)]
    )
    assert [s.artist for s in stats] == ["New", "Mid", "Old"]


def test_metric_tracks():
    stats = aggregate(
        [
            rec("Loop", "single", "one song", 50),
            rec("Wide", "album", "a", 1),
            rec("Wide", "album", "b", 1),
            rec("Wide", "album", "c", 1),
        ],
        metric="tracks",
    )
    assert [s.artist for s in stats] == ["Wide", "Loop"]


def test_track_ids_kept_for_artwork_lookup():
    stats = aggregate([rec("A", "a", "t1", 1, tid="ID1"), rec("A", "a", "t2", 1, tid="ID2")])
    assert stats[0].track_ids == ["ID1", "ID2"]


def test_unknown_metric():
    with pytest.raises(ValueError):
        aggregate([], metric="minutes")
