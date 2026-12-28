"""Telegram live test: text + screenshot, 2 nakli photo failures, duplicate check. Real state ko nahi chhoota."""
import base64
import matplotlib.pyplot as plt
import pandas as pd
import scanner

scanner.TELEGRAM_STATE_FILE = 'selftest_state.json'
real_post = scanner.requests.post
calls = []

class FakeFail:
    ok = False
    def json(self):
        return {'ok': False, 'error_code': 500, 'description': 'simulated failure (selftest)'}

def post(url, **kwargs):
    method = url.rsplit('/', 1)[1]
    calls.append(method)
    if method == 'sendPhoto' and calls.count('sendPhoto') <= 2:
        return FakeFail()
    return real_post(url, **kwargs)

scanner.requests.post = post
plt.figure(figsize=(4, 3)); plt.plot([1, 3, 2, 4]); plt.title('TEST ONLY'); plt.savefig('selftest.png'); plt.close()
df = pd.DataFrame([{'Coin': 'TEST-NOT-A-SIGNAL', 'Signal Type': 'TEST', 'Side': 'TEST', 'Structure': 'SELFTEST',
                    'Rejection IST': 'selftest', 'Image': 'selftest.png'}])
scanner.send_telegram_alerts(df)
assert calls == ['sendMessage', 'sendPhoto', 'sendPhoto', 'sendPhoto'], calls
assert all(e['photo_sent'] for e in scanner._load_telegram_state().values())
print('SELFTEST PASS: text delivered, photo delivered on attempt 3')
scanner.send_telegram_alerts(df)
assert len(calls) == 4, calls
print('SELFTEST PASS: duplicate not resent')
