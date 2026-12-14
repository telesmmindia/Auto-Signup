"""
Offline-convert Telethon .session files to StringSessions, and (optionally)
test-connect a sample. Run with -I. Paths passed as args.

  convert <session_dir> <out_json>       -- offline, no network
  test <session_dir> <api_id> <api_hash> <n>   -- connect first n, get_me
"""
import json
import os
import sys
import glob
import asyncio

from telethon.sessions import SQLiteSession, StringSession


def convert(session_dir, out_json):
    rows = []
    bad = []
    for path in sorted(glob.glob(os.path.join(session_dir, "*.session"))):
        phone = os.path.splitext(os.path.basename(path))[0]
        try:
            # SQLiteSession wants the path WITHOUT the .session suffix
            sq = SQLiteSession(path[:-len(".session")])
            if not sq.auth_key:
                bad.append((phone, "no auth_key"))
                continue
            ss = StringSession()
            ss.set_dc(sq.dc_id, sq.server_address, sq.port)
            ss.auth_key = sq.auth_key
            rows.append({"phone": phone, "label": phone, "session": StringSession.save(ss)})
            sq.close()
        except Exception as e:
            bad.append((phone, str(e)))
    with open(out_json, "w") as f:
        json.dump(rows, f)
    print(f"converted {len(rows)} sessions, {len(bad)} bad")
    for p, why in bad[:10]:
        print(f"  BAD {p}: {why}")


async def _test_one(string_session, api_id, api_hash):
    from telethon import TelegramClient
    client = TelegramClient(StringSession(string_session), api_id, api_hash)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return ("unauth", None)
        me = await client.get_me()
        return ("ok", f"{me.id} {(me.first_name or '')[:15]} @{me.username or '-'}")
    except Exception as e:
        return ("error", str(e)[:80])
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def test(session_dir, api_id, api_hash, n):
    files = sorted(glob.glob(os.path.join(session_dir, "*.session")))[:n]
    for path in files:
        phone = os.path.splitext(os.path.basename(path))[0]
        sq = SQLiteSession(path[:-len(".session")])
        ss = StringSession()
        ss.set_dc(sq.dc_id, sq.server_address, sq.port)
        ss.auth_key = sq.auth_key
        sq.close()
        status, info = await _test_one(StringSession.save(ss), int(api_id), api_hash)
        print(f"  {phone}: {status}  {info or ''}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "convert":
        convert(sys.argv[2], sys.argv[3])
    elif cmd == "test":
        asyncio.run(test(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])))
