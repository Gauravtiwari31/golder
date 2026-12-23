import asyncio
import inspect
import os
import random
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fakes import FakeClient, MemoryStore

from tgvault.crypto import WrongPassphrase, new_header, unlock
from tgvault.index import Index
from tgvault.store import MissingMessage, TelegramStore
from tgvault.vault import Vault, VaultError, header_record, norm

CHUNK = 1024
run = asyncio.run


@pytest.fixture(scope="module")
def hk():
    return new_header("correct horse battery", n=2**14)   # small n = fast tests


def make(tmp_path, hk, name="index.db"):
    header, key = hk
    store = MemoryStore()
    run(store.put_text(header_record(header)))
    return Vault(store, Index(tmp_path / name), key, CHUNK, workers=3)


def rand_file(tmp_path, size, name="src.bin", seed=0):
    p = tmp_path / name
    p.write_bytes(random.Random(seed).randbytes(size))
    return p


async def collect(ait):
    return [x async for x in ait]


# ------------------------------------------------------------------ core
@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 7 * CHUNK + 5])
def test_roundtrip(tmp_path, hk, size):
    v = make(tmp_path, hk)
    src = rand_file(tmp_path, size)
    run(v.put(src, "a/f.bin"))
    out = tmp_path / "out.bin"
    run(v.get("/a/f.bin", out))
    assert out.read_bytes() == src.read_bytes()
    assert abs(out.stat().st_mtime - src.stat().st_mtime) < 0.01


def test_tampered_chunk_is_rejected(tmp_path, hk):
    v = make(tmp_path, hk)
    run(v.put(rand_file(tmp_path, 3 * CHUNK), "/f"))
    c = v.index.chunks(v.index.latest("/f")["fid"])[1]
    blob = bytearray(v.store.blobs[c["msg_id"]])
    blob[40] ^= 1                                         # one flipped bit
    v.store.blobs[c["msg_id"]] = bytes(blob)
    with pytest.raises(VaultError, match="authentication"):
        run(v.get("/f", tmp_path / "o"))
    assert not (tmp_path / "o").exists() and not (tmp_path / "o.part").exists()


def test_swapped_chunks_are_rejected(tmp_path, hk):
    v = make(tmp_path, hk)
    run(v.put(rand_file(tmp_path, 3 * CHUNK), "/f"))
    fid = v.index.latest("/f")["fid"]
    c1 = v.index.chunks(fid)[1]
    v.index.add_chunk(fid, 0, c1["msg_id"], c1["size"], c1["enc_size"], c1["sha256"])  # 0 -> chunk 1's msg
    with pytest.raises(VaultError, match="authentication"):
        run(v.get("/f", tmp_path / "o"))


def test_wrong_passphrase(hk):
    header, key = hk
    assert unlock("correct horse battery", header) == key
    with pytest.raises(WrongPassphrase):
        unlock("correct horse battery!", header)


def test_norm():
    assert norm("docs\\2026//a.pdf") == "/docs/2026/a.pdf"
    assert norm("/") == "/"
    with pytest.raises(VaultError):
        norm("../etc/passwd")


def test_force_replace(tmp_path, hk):
    v = make(tmp_path, hk)
    run(v.put(rand_file(tmp_path, 100, "a"), "/f"))
    b = rand_file(tmp_path, 200, "b", seed=1)
    with pytest.raises(VaultError, match="exists"):
        run(v.put(b, "/f"))
    run(v.put(b, "/f", force=True))
    assert [r["size"] for r in v.ls()] == [200]
    assert run(v.gc(timedelta(0))) == []                 # old copy already deleted, nothing leaked


# ------------------------------------------------------------------ crash safety
def test_resume_uploads_only_missing_chunks(tmp_path, hk):
    v = make(tmp_path, hk)
    src = rand_file(tmp_path, 10 * CHUNK)
    v.store.fail_after = 4                                # "wifi drops" after 4 chunks
    with pytest.raises(ConnectionError):
        run(v.put(src, "/big"))
    assert v.index.latest("/big") is None                 # invisible until committed
    v.store.fail_after = None
    run(v.put(src, "/big"))
    assert v.store.blob_puts == 10                        # 4 + 6: nothing uploaded twice
    run(v.get("/big", tmp_path / "o"))
    assert (tmp_path / "o").read_bytes() == src.read_bytes()


def test_resume_refuses_changed_file(tmp_path, hk):
    v = make(tmp_path, hk)
    src = rand_file(tmp_path, 10 * CHUNK)
    v.store.fail_after = 4
    with pytest.raises(ConnectionError):
        run(v.put(src, "/big"))
    data = bytearray(src.read_bytes())
    data[0] ^= 1
    src.write_bytes(bytes(data))
    v.store.fail_after = None
    with pytest.raises(VaultError, match="--restart"):
        run(v.put(src, "/big"))
    run(v.put(src, "/big", restart=True))
    run(v.get("/big", tmp_path / "o"))
    assert (tmp_path / "o").read_bytes() == bytes(data)


def test_rebuild_index_from_log(tmp_path, hk):
    v = make(tmp_path, hk)
    files = {f"/d/{i}.bin": rand_file(tmp_path, i * 700 + 3, f"s{i}", seed=i) for i in range(5)}
    for remote, p in files.items():
        run(v.put(p, remote))
    run(v.rm("/d/2.bin"))
    laptop2 = Vault(v.store, Index(tmp_path / "new.db"), v.key, CHUNK)   # empty index
    assert run(laptop2.rebuild()) == []
    assert [r["path"] for r in laptop2.ls()] == ["/d/0.bin", "/d/1.bin", "/d/3.bin", "/d/4.bin"]
    run(laptop2.get("/d/4.bin", tmp_path / "o"))
    assert (tmp_path / "o").read_bytes() == files["/d/4.bin"].read_bytes()


def test_rm_crash_after_tombstone(tmp_path, hk):
    v = make(tmp_path, hk)
    run(v.put(rand_file(tmp_path, 3 * CHUNK), "/f"))
    real_delete = v.store.delete

    async def crash(ids):
        raise ConnectionError("power cut")

    v.store.delete = crash
    with pytest.raises(ConnectionError):
        run(v.rm("/f"))
    v.store.delete = real_delete
    assert run(v.rebuild()) == [] and v.ls() == []        # the tombstone wins
    assert len(run(v.gc(timedelta(0), delete=True))) == 4  # 3 chunks + 1 commit
    assert len(v.store.msgs) == 2                         # header + tombstone


def test_gc_protects_live_and_inflight(tmp_path, hk):
    v = make(tmp_path, hk)
    run(v.put(rand_file(tmp_path, 2 * CHUNK, "a"), "/live"))
    v.store.fail_after = v.store.blob_puts + 2           # next upload dies after 2 chunks
    with pytest.raises(ConnectionError):
        run(v.put(rand_file(tmp_path, 6 * CHUNK, "b", seed=1), "/partial"))
    v.store.fail_after = None
    assert run(v.gc(timedelta(0))) == []                  # live + local in-flight upload are safe
    other = Vault(v.store, Index(tmp_path / "other.db"), v.key, CHUNK)   # second device
    assert run(other.gc(timedelta(hours=24))) == []       # young orphans: protected by grace
    assert len(run(other.gc(timedelta(0)))) == 2          # old enough: garbage (dry run)
    run(v.get("/live", tmp_path / "o"))


def test_duplicate_chunk_after_retry(tmp_path, hk):
    v = make(tmp_path, hk)
    src = rand_file(tmp_path, 3 * CHUNK)
    run(v.put(src, "/f"))
    fid = v.index.latest("/f")["fid"]
    c1 = v.index.chunks(fid)[1]
    # a retried send can leave a second copy of the same chunk in the channel
    run(v.store.put_blob(v.store.blobs[c1["msg_id"]], "dup", f"tgv1:c:{fid}:1"))
    assert run(v.gc(timedelta(0), delete=True)) == [c1["msg_id"]]   # one copy removed...
    run(v.get("/f", tmp_path / "o"))                                  # ...and the file still reads
    assert (tmp_path / "o").read_bytes() == src.read_bytes()


def test_verify(tmp_path, hk):
    v = make(tmp_path, hk)
    run(v.put(rand_file(tmp_path, 3 * CHUNK), "/f"))
    assert run(v.verify()) == [] and run(v.verify(deep=True)) == []
    c = v.index.chunks(v.index.latest("/f")["fid"])[2]
    run(v.store.delete([c["msg_id"]]))
    assert "missing" in run(v.verify())[0]
    assert "gone" in run(v.verify(deep=True))[0]


# ------------------------------------------------------------------ Telegram adapter
def test_telegram_store_adapter():
    fc = FakeClient(flood_upload=True, flood_send=True)
    s = TelegramStore(fc, channel="chan")
    data = os.urandom(5000)
    mid = run(s.put_blob(data, "x.00001.bin", "tgv1:c:f:1"))   # upload + send each hit a flood wait
    assert fc.uploads == [("x.00001.bin", data, 512, 5000)]    # retried with a fresh stream, once
    assert fc.sent == [("x.00001.bin", "tgv1:c:f:1", True)]     # send retry reused the upload
    assert run(s.get_blob(mid)) == data
    seen = []
    assert run(s.get_blob(mid, lambda *a: seen.append(a))) == data and seen == [(5000, 5000)]
    assert run(s.sizes([mid, 999])) == {mid: 5000, 999: None}
    with pytest.raises(MissingMessage):
        run(s.get_blob(999))
    t = run(s.put_text("tgv1:tomb:f"))
    assert [(e.msg_id, e.text, e.size) for e in run(collect(s.scan()))] == [
        (mid, "tgv1:c:f:1", 5000), (t, "tgv1:tomb:f", None)]
    run(s.delete([mid]))
    assert run(s.sizes([mid])) == {mid: None}


def test_telethon_contract():
    """The kwargs TelegramStore passes must exist in the installed Telethon."""
    from telethon import TelegramClient
    want = {"upload_file": {"part_size_kb", "file_size", "file_name"},
            "send_file": {"caption", "force_document"},
            "send_message": {"link_preview"},
            "get_messages": {"ids"},
            "download_file": {"file", "part_size_kb", "file_size", "progress_callback"},
            "delete_messages": {"message_ids"},
            "iter_messages": {"reverse", "min_id", "wait_time"}}
    for name, params in want.items():
        have = set(inspect.signature(getattr(TelegramClient, name)).parameters)
        assert params <= have, (name, params - have)


# ------------------------------------------------------------------ CLI, end to end
def test_cli_end_to_end(tmp_path, monkeypatch, capsys):
    import tgvault.cli as cli
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text('api_id = 1\napi_hash = "x"\nchunk_mib = 1\n')
    monkeypatch.setenv("TGVAULT_HOME", str(home))
    monkeypatch.setenv("TGVAULT_PASSPHRASE", "correct horse battery")
    store = MemoryStore()

    async def fake_connect(*args):
        async def disconnect():
            pass
        return SimpleNamespace(disconnect=disconnect)

    async def fake_open_channel(client, name, cid, create):
        return "chan", 42

    monkeypatch.setattr(cli, "connect", fake_connect)
    monkeypatch.setattr(cli, "open_channel", fake_open_channel)
    monkeypatch.setattr(cli, "TelegramStore", lambda client, chan: store)

    src = tmp_path / "docs"
    (src / "sub").mkdir(parents=True)
    (src / "a.txt").write_bytes(b"hello")
    (src / "sub" / "b.bin").write_bytes(os.urandom(3 * 2**20 + 7))     # 4 chunks of 1 MiB

    cli.main(["init"])
    cli.main(["put", "-r", str(src), "/backup"])
    cli.main(["put", "-r", str(src), "/backup"])                       # second run: all skipped
    cli.main(["ls"])
    out = capsys.readouterr().out
    assert "/backup/a.txt" in out and "/backup/sub/b.bin" in out and "skip" in out
    cli.main(["get", "-r", "/backup", str(tmp_path / "restore")])
    assert (tmp_path / "restore" / "sub" / "b.bin").read_bytes() == (src / "sub" / "b.bin").read_bytes()
    cli.main(["rm", "/backup/a.txt"])
    cli.main(["verify", "--deep"])
    (home / "index.db").unlink()                                       # lose the index...
    cli.main(["init"])                                                 # ...get it back from the log
    capsys.readouterr()
    cli.main(["ls"])
    out = capsys.readouterr().out
    assert "/backup/sub/b.bin" in out and "/backup/a.txt" not in out
