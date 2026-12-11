"""Telegram delivery without Hermes: the Bot API client and the telegram_bot delivery mode."""
import json

import pytest

from helpers import FAKE_KEY, FakeImmich, make_package
from ready_to_post.delivery import DeliveryError, HermesSend, TelegramBot
from ready_to_post.service import Config, run

TOKEN = "123456:FAKE-token-not-real_abcdefghijklmnop"


class FakeTelegram:
    def __init__(self):
        self.calls, self.fail = [], None

    def __call__(self, method, url, headers, body, timeout):
        assert method == "POST" and url.startswith("https://api.telegram.org/bot")
        name = url.rsplit("/", 1)[1]
        if self.fail and self.fail(name, body):
            return 400, json.dumps({"ok": False, "description": f"Bad Request: token {TOKEN} rejected"}).encode()
        self.calls.append((name, body))
        return 200, b'{"ok": true, "result": {}}'


@pytest.fixture
def token_file(tmp_path):
    path = tmp_path / "bot.token"
    path.write_text(TOKEN + "\n")
    path.chmod(0o600)
    return path


def test_the_bot_client_sends_photos_documents_and_text_to_one_chat(token_file, tmp_path):
    fake = FakeTelegram()
    bot = TelegramBot(str(token_file), "-1001234", transport=fake)
    img = tmp_path / "01.jpg"
    img.write_bytes(b"\xff\xd8jpeg")
    bot.send_media(img)
    bot.send_media(img, as_document=True)
    bot.send_text("Hello")
    assert [c[0] for c in fake.calls] == ["sendPhoto", "sendDocument", "sendMessage"]
    assert all(b'name="chat_id"\r\n\r\n-1001234' in body for _, body in fake.calls)
    assert b"\xff\xd8jpeg" in fake.calls[0][1] and b"Hello" in fake.calls[2][1]


def test_errors_never_carry_the_token(token_file):
    fake = FakeTelegram()
    fake.fail = lambda name, body: True
    bot = TelegramBot(str(token_file), "42", transport=fake)
    with pytest.raises(DeliveryError) as err:
        bot.send_text("x")
    assert TOKEN not in str(err.value) and "[token]" in str(err.value)

    def broken(*a):
        raise OSError(f"cannot reach https://api.telegram.org/bot{TOKEN}/sendMessage")
    with pytest.raises(DeliveryError) as err:
        TelegramBot(str(token_file), "42", transport=broken).send_text("x")
    assert TOKEN not in str(err.value)


def test_bad_chat_ids_and_loose_token_files_are_refused(token_file):
    for chat in ("", "@channel", "42; rm -rf /"):
        with pytest.raises(DeliveryError, match="chat"):
            TelegramBot(str(token_file), chat, transport=FakeTelegram())
    token_file.chmod(0o644)
    with pytest.raises(DeliveryError, match="600"):
        TelegramBot(str(token_file), "42", transport=FakeTelegram())


def test_hermes_send_refuses_odd_targets():
    with pytest.raises(DeliveryError):
        HermesSend("--to=evil")
    HermesSend("telegram:-100123")


def test_run_with_telegram_bot_delivery_sends_everything_once(tmp_path, token_file):
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    key = tmp_path / "immich.key"
    key.write_text(FAKE_KEY + "\n")
    key.chmod(0o600)
    cfg = Config(immich_url="http://immich.test:2283/api", immich_key_file=str(key), outbox_dir=str(outbox),
                 state_dir=str(tmp_path / "state"), delivery="telegram_bot",
                 telegram_bot_token_file=str(token_file), telegram_chat_id="42")
    folder = make_package(outbox, n=2)
    tg, immich = FakeTelegram(), FakeImmich()
    tg.fail = lambda name, body: name == "sendPhoto" and b"02.jpg" in body and not getattr(tg, "healed", False)
    out = run(cfg, str(folder), transport=immich, telegram_transport=tg)
    assert out["status"] != "complete" and TOKEN not in json.dumps(out)
    assert [c[0] for c in tg.calls] == ["sendPhoto"]                 # stopped at the failing image
    tg.healed = True
    out = run(cfg, str(folder), transport=immich, telegram_transport=tg)
    assert out["status"] == "complete", out
    names = [c[0] for c in tg.calls]
    assert names.count("sendPhoto") == 2 and names[2:] and set(names[2:]) == {"sendMessage"}
    again = run(cfg, str(folder), transport=immich, telegram_transport=tg)
    assert again["status"] == "complete" and len(tg.calls) == len(names)
