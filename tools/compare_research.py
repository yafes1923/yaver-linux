"""Opt-in research experiment; does not change Yaver providers or settings.

Only public questions from brave15_questions.json are sent. Secrets go through
Secret Service stdin/stdout in memory, never argv, files, or result logs.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ['application', 'jarvis-research-comparison', 'service', 'gemini-api']


def clean(value):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = re.sub(r'AIza[\w-]+|AQ\.[\w.-]{15,}|ya29\.[\w.-]+|eyJ[\w.-]+', '[gizlendi]', text)
    text = re.sub(r'(?i)(bearer\s+)\S+', r'\1[gizlendi]', text)
    return re.sub(r'[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}', '[hesap]', text)


def keyring(operation, key=None):
    command = ['secret-tool', operation]
    if operation == 'store':
        command += ['--label=Yaver araştırma karşılaştırması Gemini API']
    result = subprocess.run(command + SERVICE, input=key, text=True,
                            capture_output=True, timeout=12)
    if result.returncode:
        raise RuntimeError('Güvenli kimlik deposuna erişilemedi veya anahtar bulunamadı.')
    return result.stdout.strip() if operation == 'lookup' else None


def valid_key_input(key):
    # Key prefixes are provider implementation details and can change.
    return isinstance(key, str) and 8 <= len(key) <= 512 and all(33 <= ord(c) <= 126 for c in key)


def api(path, key, body=None):
    request = urllib.request.Request(
        'https://generativelanguage.googleapis.com/v1beta/' + path,
        data=json.dumps(body).encode() if body else None,
        headers={'x-goog-api-key': key, 'Content-Type': 'application/json'})
    # Do not forward credentials on redirects.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=45) as response:
            return response.status, json.loads(response.read(2_000_001))
    except urllib.error.HTTPError as exc:
        data = exc.read(20000).decode(errors='replace')
        return exc.code, {'error': clean(data.replace(key, '[gizlendi]'))}
    except (urllib.error.URLError, TimeoutError, socket.timeout):
        return 'network_error', {'error': 'Ağ bağlantısı veya zaman aşımı; yeniden deneme yapılmadı.'}


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(clean(value))
    temp.chmod(0o600)
    temp.replace(path)


def list_models(key):
    models = []
    token = ''
    for _ in range(10):
        status, data = api('models?' + urlencode({'pageSize': 1000, **({'pageToken': token} if token else {})}), key)
        if status != 200:
            return {'status': status, 'data': data, 'partial_models': models}
        models.extend(data.get('models', []))
        token = data.get('nextPageToken', '')
        if not token:
            return {'status': 200, 'data': {'models': models}, 'complete': True}
    return {'status': 'page_limit', 'data': {'models': models}, 'complete': False}


def setup():
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QLabel, QLineEdit, QCheckBox, QPushButton
    app = QApplication([])
    dialog = QDialog()
    dialog.setWindowTitle('Yaver — Güvenli Gemini API girişi')
    dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    dialog.resize(700, 220)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel('AI Studio API anahtarını buraya girin. Anahtar yalnız güvenli depoya yazılır.\n'
                            'Model/arama çağrısı bu pencereden yapılmaz. Anahtarı sohbete göndermeyin.'))
    field = QLineEdit()
    field.setEchoMode(QLineEdit.Password)
    layout.addWidget(field)
    free = QCheckBox('Projem Free tier; faturalandırma bağlı değil. Yalnız ücretsiz test istiyorum.')
    layout.addWidget(free)
    status = QLabel('')
    layout.addWidget(status)
    button = QPushButton('Güvenli depoya kaydet')
    layout.addWidget(button)
    def store():
        if not free.isChecked():
            status.setText('API testi için faturalandırmanın kapalı olduğunu doğrulayın.')
            return
        key = field.text().strip()
        if not valid_key_input(key):
            status.setText('Google API anahtarının biçimini kontrol edin.')
            return
        try:
            keyring('store', key)
            if keyring('lookup') != key:
                raise RuntimeError('Geri okuma başarısız.')
            field.clear()
            save(ROOT / '.dev/research-comparison/free-tier-consent.json',
                 {'free_tier_confirmed': True, 'at': datetime.now().astimezone().isoformat()})
            status.setText('Anahtar güvenli depoya kaydedildi ve geri okundu.')
            button.setEnabled(False)
            QTimer.singleShot(1800, dialog.accept)
        except Exception:
            status.setText('Güvenli depo işlemi başarısız; düz metin yedeği oluşturulmadı.')
    button.clicked.connect(store)
    QTimer.singleShot(300000, dialog.reject)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    def visibility():
        save(ROOT / '.dev/research-comparison/key-dialog-status.json',
             {'platform': app.platformName(), 'visible': dialog.isVisible(),
              'exposed': bool(dialog.windowHandle() and dialog.windowHandle().isExposed())})
    QTimer.singleShot(1000, visibility)
    app.exec()


def cli(question, directory, model):
    work = directory / 'cli-workspace'
    work.mkdir(parents=True, exist_ok=True)
    settings = work / '.gemini/settings.json'
    # Existing official OAuth cache is used in place, never copied.
    save(settings, {'security': {'auth': {'selectedType': 'oauth-personal'}},
                    'tools': {'core': ['google_web_search']},
                    'mcpServers': {}, 'mcp': {'excluded': ['*']},
                    'hooksConfig': {'enabled': False},
                    'general': {'enableAutoUpdate': False, 'enableAutoUpdateNotification': False},
                    'model': {'maxSessionTurns': 5},
                    'context': {'fileName': '__NO_RESEARCH_CONTEXT__.md'},
                    'telemetry': {'enabled': False},
                    'privacy': {'usageStatisticsEnabled': False}})
    env = dict(os.environ)
    for name in list(env):
        if name.startswith(('GEMINI_', 'GOOGLE_', 'GCLOUD_', 'VERTEX_')):
            env.pop(name)
    prompt = (f'Tarih {datetime.now().astimezone().isoformat()}. Soruyu mutlaka google_web_search '
              'aracıyla güncel araştır. Türkçe, en çok 180 kelimeyle yanıtla. İddialara kaynak URL ve '
              'yayın/veri tarihi ver. Doğrulayamadığını belirt. Dosya veya sistem işlemi yapma. Soru: ' + question)
    command = ['gemini', '-m', model, '-p', prompt, '--output-format', 'stream-json',
               '--extensions', '', '--allowed-tools', 'google_web_search']
    process = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    try:
        output, error = process.communicate(timeout=100)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            output, error = process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, error = process.communicate()
        return {'status': 'timeout', 'output': clean(output), 'error': clean(error)}
    events = []
    for line in output.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return {'status': process.returncode, 'events': events,
            'error': clean(error), 'output': clean(output)}


def agy(question, directory, model):
    work = directory / 'antigravity-workspace'
    work.mkdir(parents=True, exist_ok=True)
    settings = directory / 'antigravity-session.json'
    save(settings, {'useG1Credits': False, 'modelProvider': '',
                    'allowNonWorkspaceAccess': False, 'enableTerminalSandbox': True,
                    'statusLine': {'enabled': False}, 'title': {'enabled': False},
                    'permissions': {'deny': ['command(*)', 'write_file(*)', 'read_file(*)', 'mcp(*)'],
                                    'allow': ['read_url(*)', 'web_search(*)']}})
    prompt = (f'Tarih {datetime.now().astimezone().isoformat()}. Güncel Google Search/web search '
              'aracını gerçekten kullan. Türkçe en çok 180 kelimeyle yanıtla; iddialar için doğrudan '
              'kaynak URL ve yayın/veri tarihi ver. Doğrulayamadığını belirt. Dosya, komut veya '
              'alt ajan kullanma. Soru: ' + question)
    env = dict(os.environ)
    for name in list(env):
        if name.startswith(('GEMINI_', 'GOOGLE_', 'GCLOUD_', 'VERTEX_')):
            env.pop(name)
    process = subprocess.Popen(['agy', '-p', prompt, '--model', model,
                                '--settings', str(settings.resolve()),
                                '--output-format', 'stream-json', '--print-timeout', '90s',
                                '--disable-slash-commands'], cwd=work, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        output, error = process.communicate(timeout=100)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            output, error = process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, error = process.communicate()
        return {'status': 'timeout', 'output': clean(output), 'error': clean(error)}
    events = []
    for line in output.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return {'status': process.returncode, 'events': events, 'error': clean(error), 'output': clean(output)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--setup-key', action='store_true')
    parser.add_argument('--method', choices=['cli', 'agy', 'api', 'models'])
    parser.add_argument('--model', default='gemini-3.8-flash')
    parser.add_argument('--limit', type=int, default=1)
    parser.add_argument('--output', type=Path, default=ROOT / '.dev/research-comparison')
    args = parser.parse_args()
    os.umask(0o077)
    if args.setup_key:
        setup()
        return
    if not args.method:
        parser.error('--method veya --setup-key gereklidir')
    args.output.mkdir(parents=True, exist_ok=True)
    if args.method == 'models':
        key = keyring('lookup')
        result = list_models(key)
        save(args.output / 'models.json', result)
        print('Model listesi HTTP', result['status'])
        return
    consent = ROOT / '.dev/research-comparison/free-tier-consent.json'
    if args.method == 'api' and not (consent.is_file() and json.loads(consent.read_text()).get('free_tier_confirmed')):
        raise SystemExit('Free tier/faturalandırma kapalı doğrulaması yok; API çağrısı yapılmadı.')
    rows = json.loads((ROOT / 'tests/fixtures/brave15_questions.json').read_text())
    for index, row in enumerate(rows[:max(0, min(args.limit, 15))], 1):
        target = args.output / f'{args.method}-{index:02d}.json'
        if target.exists():
            print(index, 'önceden kayıtlı; yeniden gönderilmedi', flush=True)
            continue
        save(target, {'query': row['text'], 'status': 'in_flight_no_automatic_replay'})
        started = time.monotonic()
        if args.method == 'cli':
            result = cli(row['text'], args.output, args.model)
        elif args.method == 'agy':
            result = agy(row['text'], args.output, args.model)
        else:
            status, data = api('models/' + args.model + ':generateContent', keyring('lookup'),
                               {'contents': [{'parts': [{'text': row['text'] + '\n'
                                  'Güncel Google aramasıyla Türkçe cevapla; kaynak ve tarih belirt.'}]}],
                                'tools': [{'google_search': {}}],
                                'generationConfig': {'maxOutputTokens': 1500}})
            result = {'status': status, 'data': data}
        result.update(query=row['text'], model=args.model,
                      measured_at=datetime.now().astimezone().isoformat(),
                      seconds=round(time.monotonic() - started, 3))
        save(target, result)
        print(index, result['status'], result['seconds'], flush=True)
        if result['status'] not in (0, 200):
            print('Hata/kota nedeniyle tur durdu; kör tekrar yapılmadı.', flush=True)
            break


if __name__ == '__main__':
    main()
