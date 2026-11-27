import hashlib
from datetime import datetime, timedelta

import pytest
import requests

from music_recap import music, scrobble
from music_recap.music import TrackRow
from music_recap.scrobble import Credentials, LastFm, Ledger, build_plan

TZ = datetime.now().astimezone().tzinfo
NOW = datetime(2026, 11, 27, 12, tzinfo=TZ)
H = 3600


def ts(days_ago, hours=0):
    return int((NOW - timedelta(days=days_ago, hours=hours)).timestamp())


def row(pid, count, date, artist="A", track=None, album="Al"):
    return TrackRow(pid, artist, album, track or pid, count, date)


def answer(fake_response, codes):
    items = [{"ignoredMessage": {"code": str(c), "#text": ""}} for c in codes]
    return fake_response(payload={"scrobbles": {"scrobble": items[0] if len(items) == 1 else items}})


def client(session):
    return LastFm(Credentials("key", "secret", "sk", "me"), session=session, sleep=lambda s: None)


def test_sign_sorts_params_and_skips_format():
    params = {"token": "t", "method": "auth.getSession", "api_key": "k", "format": "json"}
    expected = hashlib.md5(b"api_keykmethodauth.getSessiontokents").hexdigest()
    assert scrobble.sign(params, "s") == expected


def test_first_run_recovers_last_play_before_chain_and_spreads_interval():
    t0, t1 = ts(4), ts(2)
    chain = [
        (t0, {"a": row("a", 3, ts(5))}),
        (t1, {"a": row("a", 5, ts(2, 5))}),
    ]
    plan = build_plan(chain, Ledger(), NOW)
    got = [(s.index, s.ts) for s in plan.pending]
    mid = t0 + (ts(2, 5) - t0) // 2
    assert got == [(3, ts(5)), (4, mid), (5, ts(2, 5))]
    assert plan.baseline["a"] == 2


def test_second_run_sends_nothing(tmp_path, fake_session, fake_response):
    chain = [(ts(4), {"a": row("a", 1, ts(4, 2))}), (ts(1), {"a": row("a", 3, ts(1, 1))})]
    ledger, path = Ledger(), tmp_path / "ledger.json"
    plan = build_plan(chain, ledger, NOW)
    assert len(plan.pending) == 3
    session = fake_session([answer(fake_response, [0, 0, 0])])
    res = scrobble.send(plan, ledger, path, client(session))
    assert res.accepted == 3

    reloaded = Ledger.load(path)
    assert reloaded.counts == {"a": 3} and reloaded.initialized
    assert build_plan(chain, reloaded, NOW).pending == []


def test_later_run_sends_only_new_plays():
    chain = [(ts(3), {"a": row("a", 4, ts(3, 1))}), (ts(1), {"a": row("a", 6, ts(1, 1))})]
    ledger = Ledger(counts={"a": 4}, initialized=True, last_run=ts(3))
    assert [s.index for s in build_plan(chain, ledger, NOW).pending] == [5, 6]


def test_plays_older_than_window_are_left_out():
    chain = [(ts(20), {"a": row("a", 1, ts(21))}), (ts(1), {"a": row("a", 5, ts(1, 1))})]
    plan = build_plan(chain, Ledger(), NOW)
    # Quatro reproducoes espalhadas em 19 dias: a primeira cai antes da janela.
    assert [s.index for s in plan.pending] == [3, 4, 5]
    assert plan.too_old == 1


def test_track_added_with_imported_count_is_baseline_only():
    chain = [(ts(3), {}), (ts(1), {"n": row("n", 40, ts(30))})]
    plan = build_plan(chain, Ledger(), NOW)
    assert plan.pending == [] and plan.baseline["n"] == 40


def test_track_added_and_played_in_interval_is_sent():
    chain = [(ts(3), {}), (ts(1), {"n": row("n", 2, ts(1, 2))})]
    assert [s.index for s in build_plan(chain, Ledger(), NOW).pending] == [1, 2]


def test_new_track_after_initialization_respects_last_run():
    chain = [(ts(3), {"n": row("n", 1, ts(3, 1))}), (ts(1), {"n": row("n", 1, ts(3, 1))})]
    ledger = Ledger(counts={}, initialized=True, last_run=ts(2))
    assert build_plan(chain, ledger, NOW).pending == []


def test_counter_reset_resets_baseline():
    chain = [(ts(2), {"a": row("a", 12, ts(2, 1))}), (ts(1), {"a": row("a", 2, ts(1, 1))})]
    ledger = Ledger(counts={"a": 12}, initialized=True, last_run=ts(2))
    plan = build_plan(chain, ledger, NOW)
    assert plan.pending == [] and plan.baseline["a"] == 2


def test_rows_without_artist_or_title_are_skipped():
    chain = [(ts(2), {"x": row("x", 0, 0, artist="")}), (ts(1), {"x": row("x", 2, ts(1, 1), artist="")})]
    plan = build_plan(chain, Ledger(), NOW)
    assert plan.pending == [] and plan.baseline["x"] == 2


def test_timestamps_are_unique_and_ordered():
    same = ts(1, 1)
    chain = [(ts(2), {"a": row("a", 0, 0), "b": row("b", 0, 0)}),
             (ts(1), {"a": row("a", 1, same), "b": row("b", 1, same)})]
    stamps = [s.ts for s in build_plan(chain, Ledger(), NOW).pending]
    assert stamps == [same, same + 1]


def test_batches_of_fifty(tmp_path, fake_session, fake_response):
    rows = {f"t{i}": row(f"t{i}", 1, ts(1, 1) - i) for i in range(120)}
    chain = [(ts(2), {k: row(k, 0, 0) for k in rows}), (ts(1), rows)]
    plan = build_plan(chain, Ledger(), NOW)
    session = fake_session([answer(fake_response, [0] * n) for n in (50, 50, 20)])
    res = scrobble.send(plan, Ledger(), tmp_path / "l.json", client(session))
    assert res.accepted == 120
    assert [sum(k.startswith("artist[") for k in c[1]) for c in session.calls] == [50, 50, 20]
    assert all(c[1]["method"] == "track.scrobble" and c[1]["sk"] == "sk" for c in session.calls)


def test_daily_limit_keeps_plays_pending(tmp_path, fake_session, fake_response):
    chain = [(ts(2), {"a": row("a", 0, 0)}), (ts(1), {"a": row("a", 3, ts(1, 1))})]
    ledger, path = Ledger(), tmp_path / "l.json"
    plan = build_plan(chain, ledger, NOW)
    session = fake_session([answer(fake_response, [0, 5, 5])])
    res = scrobble.send(plan, ledger, path, client(session))
    assert res.daily_limit and res.accepted == 1
    reloaded = Ledger.load(path)
    assert not reloaded.initialized
    assert [s.index for s in build_plan(chain, reloaded, NOW).pending] == [2, 3]


def test_ignored_codes_are_consumed(tmp_path, fake_session, fake_response):
    chain = [(ts(2), {"a": row("a", 0, 0)}), (ts(1), {"a": row("a", 2, ts(1, 1))})]
    ledger, path = Ledger(), tmp_path / "l.json"
    plan = build_plan(chain, ledger, NOW)
    res = scrobble.send(plan, ledger, path, client(fake_session([answer(fake_response, [2, 0])])))
    assert (res.accepted, res.ignored) == (1, 1)
    assert build_plan(chain, Ledger.load(path), NOW).pending == []


def test_interrupted_post_checks_history_and_keeps_missing_pending(tmp_path, fake_session, fake_response):
    chain = [(ts(2), {"a": row("a", 0, 0)}), (ts(1), {"a": row("a", 2, ts(1, 1))})]
    ledger, path = Ledger(), tmp_path / "l.json"
    plan = build_plan(chain, ledger, NOW)
    first = plan.pending[0].ts
    history = fake_response(payload={"recenttracks": {"track": {"date": {"uts": str(first)}}}})
    session = fake_session([requests.ReadTimeout("slow"), history])
    res = scrobble.send(plan, ledger, path, client(session))
    assert res.interrupted and res.accepted == 1
    # O POST nao foi repetido: a segunda chamada e a consulta ao historico.
    assert [c[1]["method"] for c in session.calls] == ["track.scrobble", "user.getRecentTracks"]
    assert [s.index for s in build_plan(chain, Ledger.load(path), NOW).pending] == [2]


def test_temporary_error_is_retried(fake_session, fake_response):
    session = fake_session([fake_response(payload={"error": 16, "message": "busy"}),
                            fake_response(payload={"token": "tok"})])
    assert client(session).call("auth.getToken", {})["token"] == "tok"


def test_invalid_session_asks_for_login(fake_session, fake_response):
    session = fake_session([fake_response(status=403, payload={"error": 9, "message": "Invalid session key"})])
    with pytest.raises(scrobble.AuthError):
        client(session).call("track.scrobble", {}, post=True)


def write_snapshots(directory, entries):
    for days_ago, rows in entries:
        music.write_snapshot(rows, directory, when=NOW - timedelta(days=days_ago))


def test_run_end_to_end_twice(tmp_path, fake_session, fake_response):
    snaps = tmp_path / "snaps"
    write_snapshots(snaps, [(3, [row("a", 1, ts(3, 1))]), (1, [row("a", 2, ts(1, 1))])])
    session = fake_session([answer(fake_response, [0, 0])])
    res = scrobble.run(tmp_path, snaps, now=NOW, client=client(session))
    assert res.accepted == 2
    res2 = scrobble.run(tmp_path, snaps, now=NOW, client=client(fake_session([])))
    assert res2.sent == 0


def test_run_refuses_above_limit(tmp_path):
    snaps = tmp_path / "snaps"
    write_snapshots(snaps, [(3, [row("a", 0, 0)]), (1, [row("a", 3, ts(1, 1))])])
    with pytest.raises(scrobble.ScrobbleError, match="above the limit"):
        scrobble.run(tmp_path, snaps, now=NOW, max_scrobbles=2, client=client(None))
    assert not (tmp_path / "lastfm_ledger.json").exists()


def test_dry_run_writes_no_ledger(tmp_path, capsys):
    snaps = tmp_path / "snaps"
    write_snapshots(snaps, [(3, [row("a", 0, 0)]), (1, [row("a", 1, ts(1, 1), track="Song")])])
    scrobble.run(tmp_path, snaps, now=NOW, dry_run=True)
    assert "A - Song" in capsys.readouterr().out
    assert not (tmp_path / "lastfm_ledger.json").exists()


def test_without_login_nothing_is_marked(tmp_path):
    snaps = tmp_path / "snaps"
    write_snapshots(snaps, [(3, [row("a", 0, 0)]), (1, [row("a", 1, ts(1, 1))])])
    with pytest.raises(scrobble.AuthError):
        scrobble.run(tmp_path, snaps, now=NOW)
    assert not (tmp_path / "lastfm_ledger.json").exists()


def test_concurrent_run_is_refused(tmp_path):
    with scrobble.exclusive(tmp_path / "lastfm.lock"):
        with pytest.raises(scrobble.ScrobbleError, match="another"):
            with scrobble.exclusive(tmp_path / "lastfm.lock"):
                pass


def test_late_synced_play_keeps_its_real_time():
    # Tocada no iPhone em 22/11, contagem chegou ao Mac depois do snapshot de 23/11.
    played = ts(5, 3)
    chain = [(ts(4), {"a": row("a", 1, ts(60))}), (ts(1), {"a": row("a", 3, played)})]
    got = [(s.index, s.ts) for s in build_plan(chain, Ledger(), NOW).pending]
    assert got == [(2, played - scrobble.SYNC_STEP), (3, played)]


def test_count_increase_without_new_date_is_not_sent():
    chain = [(ts(4), {"a": row("a", 2, ts(60))}), (ts(1), {"a": row("a", 3, ts(60))})]
    plan = build_plan(chain, Ledger(), NOW)
    assert plan.pending == [] and plan.baseline["a"] == 3


def test_gateway_timeout_on_post_is_not_repeated(tmp_path, fake_session, fake_response):
    chain = [(ts(2), {"a": row("a", 0, 0)}), (ts(1), {"a": row("a", 1, ts(1, 1))})]
    ledger, path = Ledger(), tmp_path / "l.json"
    plan = build_plan(chain, ledger, NOW)
    history = fake_response(payload={"recenttracks": {"track": []}})
    session = fake_session([fake_response(status=504), history])
    res = scrobble.send(plan, ledger, path, client(session))
    assert res.interrupted and res.sent == 0
    assert [c[1]["method"] for c in session.calls] == ["track.scrobble", "user.getRecentTracks"]
    assert int(session.calls[1][1]["from"]) == plan.pending[0].ts - 1


def test_service_unavailable_on_post_is_retried(fake_session, fake_response):
    session = fake_session([fake_response(status=503), fake_response(payload={"ok": 1})])
    assert client(session).call("track.scrobble", {}, post=True) == {"ok": 1}
    assert len(session.calls) == 2
