from datetime import datetime, timedelta, timezone

import pytest

from music_recap import music
from music_recap.aggregate import aggregate
from music_recap.music import TrackRow

TZ = datetime.now().astimezone().tzinfo


def row(pid, count, artist="A", album="Al", track=None, date=0):
    return TrackRow(pid, artist, album, track or pid, count, date)


def write(directory, when, rows):
    return music.write_snapshot(rows, directory, when=when)


def test_roundtrip_with_tabs_and_unicode(tmp_path):
    rows = [row("P1", 3, artist="Rosálía", album="LUX\t(Complete)", track='Say "hi"')]
    path = write(tmp_path, datetime(2026, 1, 1, 10, tzinfo=TZ), rows)
    assert path.name == "snapshot_20260101T100000.tsv"
    assert music.read_snapshot(path) == {"P1": rows[0]}


def test_diff_counts_only_increase():
    base = {"a": row("a", 5), "b": row("b", 2)}
    head = {"a": row("a", 9), "b": row("b", 2)}
    recs = music.diff_snapshots(base, head)
    assert [(r.track_id, r.plays) for r in recs] == [("a", 4)]


def test_diff_track_absent_in_base_counts_as_new():
    recs = music.diff_snapshots({}, {"n": row("n", 3)})
    assert [(r.track_id, r.plays) for r in recs] == [("n", 3)]


def test_diff_decreased_count_clamped_to_zero():
    recs = music.diff_snapshots({"a": row("a", 10)}, {"a": row("a", 4)})
    assert recs == []


def test_diff_track_removed_from_library_ignored():
    recs = music.diff_snapshots({"gone": row("gone", 10)}, {})
    assert recs == []


def test_diff_then_aggregate_by_album():
    base = {"1": row("1", 0, album="X"), "2": row("2", 1, album="X"), "3": row("3", 0, album="Y")}
    head = {
        "1": row("1", 2, album="X", date=100),
        "2": row("2", 4, album="X", date=300),
        "3": row("3", 1, album="Y", date=200),
    }
    stats = aggregate(music.diff_snapshots(base, head))
    assert [(s.album, s.plays, s.tracks, s.last_played) for s in stats] == [
        ("X", 5, 2, 300),
        ("Y", 1, 1, 200),
    ]


def _snaps(*days):
    base = datetime(2026, 1, 1, tzinfo=TZ)
    return [(base + timedelta(days=d), f"s{d}") for d in days]


def test_select_pair_nearest_edges():
    snaps = _snaps(0, 5, 10, 14, 20)
    start = datetime(2026, 1, 11, tzinfo=TZ)
    end = datetime(2026, 1, 18, 12, tzinfo=TZ)
    (tb, pb), (th, ph) = music.select_pair(snaps, start, end)
    assert (pb, ph) == ("s10", "s20")


def test_select_pair_requires_distinct_ordered_snapshots():
    # Os dois mais proximos do inicio e do fim sao o mesmo; o par precisa
    # ter base estritamente anterior ao topo.
    snaps = _snaps(0, 30)
    start = datetime(2026, 1, 29, tzinfo=TZ)
    end = datetime(2026, 1, 31, tzinfo=TZ)
    (_, pb), (_, ph) = music.select_pair(snaps, start, end)
    assert (pb, ph) == ("s0", "s30")


@pytest.mark.parametrize("n", [0, 1])
def test_select_pair_not_enough(n):
    with pytest.raises(music.NotEnoughSnapshots, match="two snapshots"):
        music.select_pair(_snaps(*range(n)), None, datetime.now(TZ))


def test_records_for_range_all_uses_single_snapshot(tmp_path):
    write(tmp_path, datetime(2026, 1, 1, tzinfo=TZ), [row("a", 7), row("b", 0)])
    recs, note, exact = music.records_for_range(tmp_path, None, datetime(2026, 1, 2, tzinfo=TZ))
    assert exact
    assert [(r.track_id, r.plays) for r in recs] == [("a", 7)]
    assert "cumulative" in note


def test_records_for_range_diff(tmp_path):
    write(tmp_path, datetime(2026, 1, 1, tzinfo=TZ), [row("a", 1)])
    write(tmp_path, datetime(2026, 1, 8, tzinfo=TZ), [row("a", 6), row("b", 2)])
    recs, note, exact = music.records_for_range(
        tmp_path, datetime(2026, 1, 1, tzinfo=TZ), datetime(2026, 1, 8, tzinfo=TZ)
    )
    assert exact
    assert sorted((r.track_id, r.plays) for r in recs) == [("a", 5), ("b", 2)]
    assert "2026-01-01" in note and "2026-01-08" in note


def test_records_for_range_single_snapshot_message(tmp_path):
    write(tmp_path, datetime(2026, 1, 1, tzinfo=TZ), [row("a", 1)])
    with pytest.raises(music.NotEnoughSnapshots) as exc:
        music.records_for_range(tmp_path, datetime(2026, 1, 1, tzinfo=TZ), datetime(2026, 1, 8, tzinfo=TZ))
    assert "music_recap snapshot" in str(exc.value)


def test_list_snapshots_ignores_foreign_files(tmp_path):
    write(tmp_path, datetime(2026, 1, 2, tzinfo=TZ), [])
    write(tmp_path, datetime(2026, 1, 1, tzinfo=TZ), [])
    (tmp_path / "snapshot_garbage.tsv").write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    names = [p.name for _, p in music.list_snapshots(tmp_path)]
    assert names == ["snapshot_20260101T000000.tsv", "snapshot_20260102T000000.tsv"]


def test_read_library_parses_jxa_json(monkeypatch):
    payload = (
        '{"ids":["P1","P2"],"artists":["A",null],"albums":["X",""],'
        '"names":["t1","t2"],"counts":[3,0],"dates":[1700000000,0]}'
    )
    monkeypatch.setattr(music, "_osascript", lambda args, script: payload)
    rows = music.read_library()
    assert rows == [TrackRow("P1", "A", "X", "t1", 3, 1700000000), TrackRow("P2", "", "", "t2", 0, 0)]


def test_osascript_permission_error_is_readable(monkeypatch):
    class Proc:
        returncode = 1
        stdout = ""
        stderr = "execution error: Not authorized to send Apple events to Music. (-1743)"

    monkeypatch.setattr(music.subprocess, "run", lambda *a, **k: Proc())
    with pytest.raises(music.MusicError, match="Automation"):
        music.read_library()


def test_records_for_range_rejects_pair_far_from_period(tmp_path):
    # Periodo que nao termina no snapshot mais recente: sem alternativa.
    write(tmp_path, datetime(2026, 1, 8, 9, tzinfo=TZ), [row("a", 1)])
    write(tmp_path, datetime(2026, 1, 8, 10, tzinfo=TZ), [row("a", 2)])
    start, end = datetime(2026, 1, 20, tzinfo=TZ), datetime(2026, 1, 27, tzinfo=TZ)
    with pytest.raises(music.PartialCoverage, match="--partial"):
        music.records_for_range(tmp_path, start, end)
    recs, _, exact = music.records_for_range(tmp_path, start, end, allow_partial=True)
    assert [(r.track_id, r.plays) for r in recs] == [("a", 1)] and exact


def test_fallback_to_last_played_date_when_period_ends_now(tmp_path):
    # Dois snapshots de hoje nao cobrem 7 dias; a data da ultima
    # reproducao diz quais faixas tocaram na semana.
    in_week = int(datetime(2026, 1, 5, tzinfo=TZ).timestamp())
    before = int(datetime(2025, 12, 1, tzinfo=TZ).timestamp())
    rows = [row("a", 9, album="X", date=in_week), row("b", 3, album="X", date=in_week),
            row("c", 50, album="Y", date=before), row("d", 0, album="Z", date=0)]
    write(tmp_path, datetime(2026, 1, 8, 9, tzinfo=TZ), rows)
    write(tmp_path, datetime(2026, 1, 8, 10, tzinfo=TZ), rows)
    start, end = datetime(2026, 1, 1, 10, tzinfo=TZ), datetime(2026, 1, 8, 10, tzinfo=TZ)
    recs, note, exact = music.records_for_range(tmp_path, start, end)
    assert not exact and "distinct tracks" in note
    assert sorted((r.track_id, r.plays) for r in recs) == [("a", 1), ("b", 1)]
    stats = aggregate(recs, "tracks")
    assert [(s.album, s.tracks) for s in stats] == [("X", 2)]


def test_fallback_with_single_snapshot(tmp_path):
    t = int(datetime(2026, 1, 7, tzinfo=TZ).timestamp())
    write(tmp_path, datetime(2026, 1, 8, tzinfo=TZ), [row("a", 4, date=t)])
    recs, _, exact = music.records_for_range(
        tmp_path, datetime(2026, 1, 1, tzinfo=TZ), datetime(2026, 1, 8, tzinfo=TZ)
    )
    assert not exact and [r.track_id for r in recs] == ["a"]
