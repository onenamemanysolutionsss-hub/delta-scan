"""Telegram offline test: text + screenshot, 2 nakli photo failures, duplicate check. Telegram ko kuch nahi bhejta."""
import os
import matplotlib.pyplot as plt
import pandas as pd

# asli secrets set hon tab bhi nakli values hi use hon (scanner import se pehle)
os.environ['TELEGRAM_BOT_TOKEN'] = 'selftest-fake-token'
os.environ['TELEGRAM_CHAT_ID'] = '0'
import scanner

scanner.TELEGRAM_STATE_FILE = 'selftest_state.json'
if os.path.exists(scanner.TELEGRAM_STATE_FILE):
    os.remove(scanner.TELEGRAM_STATE_FILE)
calls = []

class FakeFail:
    ok = False
    def json(self):
        return {'ok': False, 'error_code': 500, 'description': 'simulated failure (selftest)'}

class FakeOk:
    ok = True
    def json(self):
        return {'ok': True}

def post(url, **kwargs):
    method = url.rsplit('/', 1)[1]
    calls.append(method)
    if method == 'sendPhoto' and calls.count('sendPhoto') <= 2:
        return FakeFail()
    return FakeOk()

scanner.requests.post = post
plt.figure(figsize=(4, 3)); plt.plot([1, 3, 2, 4]); plt.title('TEST ONLY'); plt.savefig('selftest.png'); plt.close()
df = pd.DataFrame([{'Coin': 'TEST-NOT-A-SIGNAL', 'Signal Type': 'TEST', 'Side': 'TEST', 'Structure': 'SELFTEST',
                    'Rejection IST': 'selftest', 'Image': 'selftest.png'}])
scanner.send_telegram_alerts(df)
assert calls == ['sendMessage', 'sendPhoto', 'sendPhoto', 'sendPhoto'], calls
assert all(e['photo_sent'] for e in scanner._load_telegram_state().values())
print('SELFTEST PASS: fake text delivered, fake photo delivered on attempt 3')
scanner.send_telegram_alerts(df)
assert len(calls) == 4, calls
print('SELFTEST PASS: duplicate not resent')
