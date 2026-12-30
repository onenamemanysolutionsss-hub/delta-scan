"""Scanner health ka Telegram alert. Sirf standard library. Trading signals ko nahi chhoota.

python health_alert.py scan <outcome>     scan step ka result ('success' ke alawa sab FAILED)
python health_alert.py stopped <outcome>  watchdog ko chain ruki mili; outcome = restart ka result
"""
import json
import os
import sys
import urllib.parse
import urllib.request

STATE_FILE = 'health_state.json'


def send(text):
    """True sirf tab jab Telegram ne message le liya. Token kabhi print nahi hota."""
    token = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
    chat = os.environ.get('TELEGRAM_CHAT_ID', '').strip()
    if not token or not chat:
        print('Health alert: Telegram secrets nahi mile.')
        return False
    try:
        data = urllib.parse.urlencode({'chat_id': chat, 'text': text}).encode()
        with urllib.request.urlopen(f'https://api.telegram.org/bot{token}/sendMessage', data=data, timeout=20) as r:
            return bool(json.load(r).get('ok'))
    except Exception as exc:  # exc mein URL (token) ho sakta hai, isliye sirf type
        print(f'Health alert send fail: {type(exc).__name__}')
        return False


def was_failed():
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            return json.load(f).get('failed') is True
    except (OSError, ValueError, AttributeError):
        return False


def save(failed):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump({'failed': failed}, f)
    output = os.environ.get('GITHUB_OUTPUT')
    if output:
        with open(output, 'a', encoding='utf-8') as f:
            f.write('changed=true\n')


def main(kind, outcome):
    log = os.environ.get('RUN_URL', '')
    if kind == 'stopped':
        result = 'naya run shuru kar diya.' if outcome == 'success' else 'restart FAIL hua, khud check karein.'
        sent = send(f'DELTA SCANNER ALERT\nScan chain ruk gayi thi; {result}\n{log}')
        print(f'Health alert (stopped) sent: {sent}')
        return
    if outcome == 'success':
        if was_failed():
            save(False)  # agli baar fail ho to dobara alert aaye
        return
    if was_failed():
        print('Health alert: pehle hi bheja ja chuka hai.')
        return
    if send(f'DELTA SCANNER ALERT\nScan FAILED. Theek hone tak signals chhoot sakte hain.\n{log}'):
        save(True)  # send fail ho to agle run mein dobara koshish
        print('Health alert (FAILED) sent.')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
