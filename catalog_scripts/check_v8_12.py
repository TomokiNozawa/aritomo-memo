# -*- coding: utf-8 -*-
u"""★v8.12 検証 — `window.__noza` の studio / catFull 重複定義の整理

  ① 静的検証: room.html 内で studio: / catFull: の定義が **各1回だけ** / marker あり /
     ROOM_DATA・CATALOG_SEED の sha256 が パッチ前と不変 / node --check
  ② 実行時検証 (playwright, ?debug=1): __noza.catFull() と __noza.studio() が
     **従来どおり** 動くこと。 パッチ前の room.html (バックアップ) を並べて配信し、
     両者の返り値・シーンへの効き方を **1対1で突き合わせる** (A/B 比較)。
       - catFull() … 返る配列を JSON 化して before/after で完全一致するか
       - studio(true/false) … 返り値 + roomGroups の visible 数 + scene.background が一致するか
  ③ 後片付け: A/B 用に置いた before コピーは 検証後に必ず消す

実行:
  bash ~/.claude/scripts/run_py.sh catalog_scripts/check_v8_12.py
    (HTTP サーバは この中で 自動的に立てる。 ポートは空いているものを自動選択)
"""
import functools
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TARGET = os.path.join(ROOT, 'room.html')

# パッチ適用直前の room.html (patch_v8_12.py を回す前に取った控え)。
# 無ければ A/B 比較だけを skip して 単体検証は続ける。
BEFORE_SRC = os.path.join(os.environ.get('TEMP', tempfile.gettempdir()),
                          'claude', 'room_before_v8_12.html')
BEFORE_COPY = os.path.join(ROOT, '_v8_12_before.html')   # 配信用の一時コピー (最後に消す)

RD_PAT = r'var ROOM_DATA = (\{.*?\});\s*\n'
CS_PAT = r'var CATALOG_SEED = (\{.*?\});\s*\n'
MARKER = u'// ★v8.12 このデバッグフックの各プロパティは 1回だけ定義する'

fails = []


def chk(cond, label, got=None):
    print(u'  [%s] %s%s' % ('OK  ' if cond else 'FAIL', label,
                            '' if got is None else (u'  -> %s' % (got,))))
    if not cond:
        fails.append(label)
    return cond


def sha(pat, s):
    m = re.search(pat, s, re.S)
    return hashlib.sha256(m.group(1).encode('utf-8')).hexdigest() if m else None


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


# ═══════════════════════════════════════════════════════════════════
# ① 静的検証
# ═══════════════════════════════════════════════════════════════════
print(u'\n■ ① 静的検証 (room.html)')
after = io.open(TARGET, encoding='utf-8', newline='').read()

chk(after.count(u'      studio: function (on) {') == 1, u'studio: の定義が 1 箇所',
    after.count(u'      studio: function (on) {'))
chk(after.count(u'      catFull: function () {') == 1, u'catFull: の定義が 1 箇所',
    after.count(u'      catFull: function () {'))
chk(after.count(MARKER) == 1, u'★v8.12 marker が 1 箇所', after.count(MARKER))
chk(after.count(u'      run: function (src) { return eval(src); },') == 1,
    u'run: は巻き込まれず 1 箇所')
# 並びが cat → studio → run → catFull → click に戻っていること
order = [k for k in re.findall(r'\n      (cat|studio|run|catFull|click): ', after)]
chk(order == ['cat', 'studio', 'run', 'catFull', 'click'],
    u'__noza の並びが cat→studio→run→catFull→click', order)

before_txt = None
if os.path.exists(BEFORE_SRC):
    before_txt = io.open(BEFORE_SRC, encoding='utf-8', newline='').read()
    chk(before_txt.count(u'      studio: function (on) {') == 2,
        u'(参考) パッチ前は studio: が 2 箇所だった',
        before_txt.count(u'      studio: function (on) {'))
    chk(sha(RD_PAT, after) == sha(RD_PAT, before_txt), u'ROOM_DATA sha256 が不変',
        sha(RD_PAT, after)[:12])
    chk(sha(CS_PAT, after) == sha(CS_PAT, before_txt), u'CATALOG_SEED sha256 が不変',
        sha(CS_PAT, after)[:12])
else:
    print(u'  [skip] パッチ前の控えが無いため sha256 の突合と A/B 比較は省略 (%s)' % BEFORE_SRC)

r = subprocess.run([sys.executable, os.path.join(HERE, '_syntax_check.py')],
                   capture_output=True, text=True)
chk(r.returncode == 0, u'node --check (全 script ブロック)',
    (r.stdout or '').strip().splitlines()[-1] if r.stdout else r.returncode)

# ═══════════════════════════════════════════════════════════════════
# ② 実行時検証 (playwright)
# ═══════════════════════════════════════════════════════════════════
print(u'\n■ ② 実行時検証 (?debug=1)')

if before_txt is not None:
    shutil.copyfile(BEFORE_SRC, BEFORE_COPY)

PORT = free_port()
handler = functools.partial(Quiet, directory=ROOT)
httpd = socketserver.TCPServer(('127.0.0.1', PORT), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
print(u'  http://127.0.0.1:%d/ で %s を配信中' % (PORT, ROOT))


def probe(pg, page_name):
    u"""1ページ分の __noza.studio / catFull の挙動を辞書で返す"""
    errs = []
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append('PAGEERROR: ' + str(e)))
    pg.goto('http://127.0.0.1:%d/%s?debug=1' % (PORT, page_name))
    pg.wait_for_function('window.__noza && window.__noza.catFull && window.__noza.studio',
                         timeout=30000)
    pg.wait_for_timeout(900)

    out = {}
    out['types'] = pg.evaluate(
        "() => ({ studio: typeof window.__noza.studio, catFull: typeof window.__noza.catFull })")
    out['catFull'] = pg.evaluate("() => window.__noza.catFull()")
    # studio(true) → 部屋を隠して背景を無地に / studio(false) → 元に戻す
    out['on'] = pg.evaluate("() => window.__noza.studio(true)")
    out['on_scene'] = pg.evaluate(
        "() => window.__noza.run('({ bg: scene.background.getHexString(),"
        " vis: Object.keys(roomGroups).filter(k => roomGroups[k].visible).length,"
        " total: Object.keys(roomGroups).length })')")
    out['off'] = pg.evaluate("() => window.__noza.studio(false)")
    out['off_scene'] = pg.evaluate(
        "() => window.__noza.run('({ bg: scene.background.getHexString(),"
        " vis: Object.keys(roomGroups).filter(k => roomGroups[k].visible).length,"
        " total: Object.keys(roomGroups).length })')")
    out['errors'] = [e for e in errs if 'firebase' not in e.lower() and 'net::' not in e]
    return out


try:
    with sync_playwright() as p:
        br = p.chromium.launch()
        pg = br.new_page(viewport={'width': 1280, 'height': 940})
        A = probe(pg, 'room.html')
        B = probe(pg, os.path.basename(BEFORE_COPY)) if before_txt is not None else None
        br.close()
finally:
    httpd.shutdown()
    if os.path.exists(BEFORE_COPY):
        os.remove(BEFORE_COPY)

chk(A['types'] == {'studio': 'function', 'catFull': 'function'},
    u'studio / catFull が どちらも function', A['types'])
chk(isinstance(A['catFull'], list) and len(A['catFull']) > 0,
    u'catFull() が配列を返す', u'%d 件' % len(A['catFull']) if isinstance(A['catFull'], list) else A['catFull'])

# catFull() の中身が CATALOG_SEED と件数・キーで整合するか
seed = json.loads(re.search(CS_PAT, after, re.S).group(1))
chk(len(A['catFull']) >= len(seed['items']),
    u'catFull() の件数 ≧ CATALOG_SEED の商品数',
    u'%d ≧ %d' % (len(A['catFull']), len(seed['items'])))
keys = sorted(A['catFull'][0].keys())
chk(keys == sorted(['id', 'name', 'model', 'w', 'd', 'h', 'type', 'room', 'zone',
                    'color', 'memo', 'specNote']),
    u'catFull() の返すキーが v5.3 当時のまま', keys)

chk(A['on'].get('studio') is True and A['on_scene']['vis'] == 0,
    u'studio(true) で roomGroups が全部隠れる',
    u'%s / visible=%d/%d' % (A['on'], A['on_scene']['vis'], A['on_scene']['total']))
chk(A['on'].get('hidden') == A['on_scene']['total'],
    u'studio(true) の返す hidden が roomGroups 数と一致',
    u'%s vs %s' % (A['on'].get('hidden'), A['on_scene']['total']))
chk(A['off'].get('studio') is False and A['off_scene']['vis'] == A['off_scene']['total'],
    u'studio(false) で 元に戻る',
    u'%s / visible=%d/%d' % (A['off'], A['off_scene']['vis'], A['off_scene']['total']))
chk(A['on_scene']['bg'] == 'f0f0f2', u'studio(true) の背景が無地 (f0f0f2)', A['on_scene']['bg'])
chk(A['off_scene']['bg'] != A['on_scene']['bg'], u'studio(false) で背景が戻る',
    A['off_scene']['bg'])
chk(not A['errors'], u'コンソールエラーなし', A['errors'][:3])

# ═══════════════════════════════════════════════════════════════════
# ③ パッチ前との A/B 比較
# ═══════════════════════════════════════════════════════════════════
if B is not None:
    print(u'\n■ ③ パッチ前 (重複あり) との A/B 比較')
    chk(json.dumps(A['catFull'], sort_keys=True, ensure_ascii=False)
        == json.dumps(B['catFull'], sort_keys=True, ensure_ascii=False),
        u'catFull() の返り値が before と完全一致', u'%d 件 vs %d 件'
        % (len(A['catFull']), len(B['catFull'])))
    for k in ('on', 'off', 'on_scene', 'off_scene', 'types'):
        chk(A[k] == B[k], u'studio 関連 %-9s が before と一致' % k,
            u'%s vs %s' % (A[k], B[k]) if A[k] != B[k] else A[k])
else:
    print(u'\n■ ③ A/B 比較は skip (パッチ前の控えが無い)')

print(u'')
if fails:
    print(u'════ FAIL %d 件 ════' % len(fails))
    for f in fails:
        print(u'   - ' + f)
    sys.exit(1)
print(u'════ 全チェック OK ════')
