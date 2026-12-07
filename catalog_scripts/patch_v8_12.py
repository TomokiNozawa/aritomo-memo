# -*- coding: utf-8 -*-
u"""nozaROOM v8.12 — room.html への冪等パッチ (デバッグフック `window.__noza` の重複定義を整理)

やること:
  ?debug=1 のときだけ生える `window.__noza = { … }` オブジェクトリテラルの中で、
  **`studio` と `catFull` が それぞれ 2回ずつ 定義されていた** のを 1回ずつに直す。
  2組目 (コメント込みで完全に同じブロック) が 1組目の直後に貼り重なっており、
  JS のオブジェクトリテラルは 後勝ち なので 1組目が黙って捨てられていた。

    ✗ before                             ✓ after
      // ★v5.3 …スタジオ撮影モード         // ★v8.12 1回だけ定義する (marker)
      studio: …           ← 捨てられる     // ★v5.3 …スタジオ撮影モード
      run: …                              studio: …
      // ★v5.3 …catFull                   run: …
      catFull: …          ← 捨てられる     // ★v5.3 …catFull
      // ★v5.3 …スタジオ撮影モード         catFull: …
      studio: …           ← これが有効     click: …
      // ★v5.3 …catFull
      catFull: …          ← これが有効
      click: …

  2組は **バイト単位で同一** なので 挙動は変わらない (実害は無かった) が、
  「片方だけ直しても効かない」 事故源なので潰す。 残すのは **前半 (run: を挟む形)** で、
  cat → studio → run → catFull → click という 元々の並びに戻る。
  重複が再発したら気づけるよう、 残した側の直前に ★v8.12 の marker コメントを1行置く。

安全装置:
  * ROOM_DATA / CATALOG_SEED の sha256 が パッチ前後で **不変** であることを assert
    (今回は JS のデバッグフックだけを触る)
  * 削除するブロックが `window.__noza = {` より後ろにあることを確認 (誤爆防止)
  * studio / catFull が 削除前は 2回・削除後は 1回 であることを assert
  * 削除するのは 「2組目が1組目の直後に連なっている」 パターンが **ちょうど1箇所** の時だけ
  * 削除位置の前後が 1文字も動いていないことを 原文と突き合わせて assert
  * 改行コードは 元ファイルのもの (CRLF) を保つ — 差分を この1ブロックだけに閉じる
  * 2回目以降の実行は 「適用 0件 / skip」 で終わる (冪等・marker で判定)

実行:  bash ~/.claude/scripts/run_py.sh catalog_scripts/patch_v8_12.py
検証:  bash ~/.claude/scripts/run_py.sh catalog_scripts/validate_room_data.py
       bash ~/.claude/scripts/run_py.sh catalog_scripts/_syntax_check.py
       bash ~/.claude/scripts/run_py.sh catalog_scripts/check_v8_12.py   (playwright)
"""
import hashlib
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TARGET = os.path.join(ROOT, 'room.html')

RD_PAT = r'var ROOM_DATA = (\{.*?\});\s*\n'
CS_PAT = r'var CATALOG_SEED = (\{.*?\});\s*\n'

MARKER = u'// ★v8.12 このデバッグフックの各プロパティは 1回だけ定義する'


def sha(pat, s):
    m = re.search(pat, s, re.S)
    assert m, u'%s が見つからない' % pat
    return hashlib.sha256(m.group(1).encode('utf-8')).hexdigest()


# ── 読み込み (改行はそのまま = CRLF を壊さない) ──────────────────
src = io.open(TARGET, encoding='utf-8', newline='').read()
orig = src
EOL = u'\r\n' if src.count(u'\r\n') > src.count(u'\n') / 2 else u'\n'

rd_before = sha(RD_PAT, src)
cs_before = sha(CS_PAT, src)

if MARKER in src:
    print(u'════ 適用0件 / skip 1件 (既に適用済み。room.html は変更なし) ════')
    print(u'  ROOM_DATA    sha256 %s' % rd_before[:12])
    print(u'  CATALOG_SEED sha256 %s' % cs_before[:12])
    sys.exit(0)


def block(lines):
    u"""行のリスト → 元ファイルの改行で連結したブロック (末尾も改行付き)"""
    return EOL.join(lines) + EOL


# 重複している 2つのプロパティ (コメント込み。 2組は バイト単位で同一)
STUDIO = block([
    u'      // ★v5.3 検証用: 家具モデル単体の「無地背景スタジオ撮影」モード。',
    u'      //   公式画像と1対1で見比べるため、床・壁・建具・設備 (roomGroups) を表示だけ切って背景を無地にする。',
    u'      //   ROOM_DATA には触らない (visible の切替のみ)。studio(false) で元に戻す。',
    u'      studio: function (on) {',
    u'        const v = (on === false) ? true : false;',
    u'        Object.keys(roomGroups).forEach(function (k) { roomGroups[k].visible = v; });',
    u'        scene.background = new THREE.Color(v ? (isDark ? 0x11161f : 0xffe9ee) : 0xf0f0f2);',
    u'        return { hidden: Object.keys(roomGroups).length, studio: !v };',
    u'      },',
])
CATFULL = block([
    u'      // ★v5.3 検証用: カタログを寸法・型・部屋込みで返す (cat() は id/name のみ)',
    u'      catFull: function () {',
    u'        return Object.keys(catalogData).map(function (id) {',
    u'          const c = catalogData[id];',
    u'          return { id: id, name: c.name, model: c.model || null, w: c.w, d: c.d, h: c.h,',
    u'                   type: c.type || null, room: c.room || null, zone: c.zone || null,',
    u"                   color: c.color || null, memo: c.memo || '', specNote: c.specNote || '' };",
    u'        });',
    u'      },',
])
DUP = STUDIO + CATFULL      # ← 2組目は この並びで 連なって貼られている

problems = []


def need(cond, msg):
    if not cond:
        problems.append(msg)
        print(u'  [FAIL ] ' + msg)
    return cond


def abort(where):
    print(u'\n════ 中断 — room.html は %s ════' % where)
    sys.exit(1)


# ── 事前チェック ────────────────────────────────────────────────
hook_at = src.find(u'window.__noza = {')
need(hook_at >= 0, u'window.__noza = { が見つからない')
need(src.count(STUDIO) == 2, u'studio ブロックが %d 箇所 (2 のはず)' % src.count(STUDIO))
need(src.count(CATFULL) == 2, u'catFull ブロックが %d 箇所 (2 のはず)' % src.count(CATFULL))
need(src.count(DUP) == 1, u'「studio の直後に catFull」 が %d 箇所 (1 のはず)' % src.count(DUP))
need(src.count(u'      studio: function (on) {') == 2,
     u'studio: の定義が %d 箇所 (2 のはず)' % src.count(u'      studio: function (on) {'))
need(src.count(u'      catFull: function () {') == 2,
     u'catFull: の定義が %d 箇所 (2 のはず)' % src.count(u'      catFull: function () {'))
if problems:
    abort(u'変更していない (想定外の版)')

dup_at = src.find(DUP)
need(dup_at > hook_at, u'削除対象が window.__noza の外にある (誤爆)')
# 1組目 (残す方) は DUP より前にある = 削除するのは 後半の重複
need(src.find(STUDIO) < dup_at, u'残す側の studio が 削除対象より後ろにある')
if problems:
    abort(u'変更していない')

# ── ① 後半の重複 (studio + catFull の2組目) を丸ごと落とす ──────
src = src[:dup_at] + src[dup_at + len(DUP):]
print(u'  [APPLY] 重複していた studio / catFull の 2組目を削除 (%d 文字 / %d 行)'
      % (len(DUP), DUP.count(EOL)))

# ── ② 残した側の直前に marker コメントを1行置く (冪等判定 + 再発の抑止) ──
head = block([u'      ' + MARKER])
need(src.count(STUDIO) == 1, u'削除後の studio ブロックが %d 箇所 (1 のはず)' % src.count(STUDIO))
if problems:
    abort(u'書き戻していない')
src = src.replace(STUDIO, head + STUDIO, 1)
print(u'  [APPLY] 残した側に ★v8.12 marker コメントを追加')

# ── 事後チェック ────────────────────────────────────────────────
need(src.count(u'      studio: function (on) {') == 1, u'studio: が 1 箇所になっていない')
need(src.count(u'      catFull: function () {') == 1, u'catFull: が 1 箇所になっていない')
need(src.count(DUP) == 0, u'重複ブロックが残っている')
need(src.count(MARKER) == 1, u'marker が 1 箇所でない')
need(src.count(u'      run: function (src) { return eval(src); },') == 1,
     u'run: を巻き込んでいる')
# 差分の大きさが 「重複ブロック削除 − marker 1行追加」 ちょうどであること
need(len(orig) - len(src) == len(DUP) - len(head),
     u'差分の大きさが想定と違う (%d)' % (len(orig) - len(src)))
# marker 挿入位置 (= 残した側の studio の直前) より前 / 削除位置より後ろ は 1文字も動いていないこと
keep_at = orig.find(STUDIO)
need(orig[:keep_at] == src[:keep_at], u'残した側の studio より前が変わっている')
need(orig[dup_at + len(DUP):] == src[dup_at + len(head):], u'削除位置より後ろが変わっている')

rd_after = sha(RD_PAT, src)
cs_after = sha(CS_PAT, src)
need(rd_after == rd_before, u'ROOM_DATA の sha256 が変わった (%s → %s)'
     % (rd_before[:12], rd_after[:12]))
need(cs_after == cs_before, u'CATALOG_SEED の sha256 が変わった (%s → %s)'
     % (cs_before[:12], cs_after[:12]))

if problems:
    abort(u'書き戻していない')

io.open(TARGET, 'w', encoding='utf-8', newline='').write(src)

print(u'')
print(u'  ROOM_DATA    sha256 %s → %s  (不変 ✓)' % (rd_before[:12], rd_after[:12]))
print(u'  CATALOG_SEED sha256 %s → %s  (不変 ✓)' % (cs_before[:12], cs_after[:12]))
print(u'  room.html %d → %d 文字 (%+d)' % (len(orig), len(src), len(src) - len(orig)))
print(u'════ 適用 2件 / skip 0件 ════')
