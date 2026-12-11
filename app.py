#!/usr/bin/env python3
"""小説探し（作り直し版）の画面：候補一覧・分析結果・評価入力。

Renderで動く薄い画面。DB（Neon）へは HTTP SQL API で読み書きする。
Python標準ライブラリのみ。

環境変数:
  DATABASE_URL  Neonの接続文字列（必須）
  APP_PASSWORD  設定するとログインが必要になる（推奨）
  PORT         待ち受けポート（Renderが渡す）
"""
import hashlib
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATABASE_URL = os.environ.get("DATABASE_URL", "")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
PORT = int(os.environ.get("PORT", "8000"))
AUTH_TOKEN = (hashlib.sha256(("nf:" + APP_PASSWORD).encode()).hexdigest()
              if APP_PASSWORD else "")

SITE_NAMES = {"hameln": "ハーメルン", "narou": "なろう",
              "kakuyomu": "カクヨム", "arcadia": "Arcadia"}


class NeonHttp:
    def __init__(self, conn_str: str):
        self.conn_str = conn_str
        host = conn_str.split("@")[-1].split("/")[0]
        self.url = f"https://{host}/sql"
        self._rows = []

    def execute(self, sql: str, params=None):
        params = list(params or [])
        parts = sql.split("%s")
        if len(parts) - 1 != len(params):
            raise ValueError("placeholder count mismatch")
        query = parts[0]
        wire = []
        for i, (p, tail) in enumerate(zip(params, parts[1:]), start=1):
            if isinstance(p, (dict, list)):
                query += f"${i}::jsonb" + tail
                wire.append(json.dumps(p, ensure_ascii=False))
            else:
                query += f"${i}" + tail
                wire.append(p)
        body = json.dumps({"query": query, "params": wire}).encode()
        payload = None
        last = None
        for attempt in range(5):
            req = urllib.request.Request(
                self.url, data=body, method="POST",
                headers={"Content-Type": "application/json",
                         "Neon-Connection-String": self.conn_str})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    payload = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise RuntimeError(f"Neon HTTP {e.code}: {e.read()[:300]!r}")
                last = e
            except Exception as e:  # 応答が失われることがあるので再試行する
                last = e
            time.sleep(1.5 * (attempt + 1))
        if payload is None:
            raise RuntimeError(f"Neon HTTP failed: {last}")
        fields = payload.get("fields", [])
        rows = []
        for row in payload.get("rows", []):
            vals = []
            for f in fields:
                v = row.get(f["name"])
                oid = f.get("dataTypeID")
                if isinstance(v, str) and oid in (20, 21, 23):
                    try:
                        v = int(v)
                    except ValueError:
                        pass
                elif isinstance(v, str) and oid in (700, 701, 1700):
                    try:
                        v = float(v)
                    except ValueError:
                        pass
                vals.append(v)
            rows.append(tuple(vals))
        self._rows = rows
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


def q(sql, params=None):
    return NeonHttp(DATABASE_URL).execute(sql, params).fetchall()


def q1(sql, params=None):
    return NeonHttp(DATABASE_URL).execute(sql, params).fetchone()


def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def fmt(v, digits=2) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.{digits}f}"
    except (TypeError, ValueError):
        return esc(v)


def as_json(v):
    if v is None:
        return {}
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return {}
    return {}


PAGE_CSS = """
body { font-family: sans-serif; margin: 0; background: #f6f6f8; color: #222; }
header { background: #2b2b3a; color: #fff; padding: 10px 16px; }
header a { color: #fff; text-decoration: none; font-weight: bold; }
main { max-width: 900px; margin: 0 auto; padding: 16px; }
.card { background: #fff; border-radius: 8px; padding: 12px 16px; margin: 10px 0;
        box-shadow: 0 1px 3px rgba(0,0,0,.08); }
.card h3 { margin: 4px 0; font-size: 17px; }
.meta { color: #666; font-size: 13px; }
.score { font-size: 22px; font-weight: bold; color: #1a5fb4; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; }
th, td { border-bottom: 1px solid #e3e3e8; padding: 6px 8px; text-align: left;
         font-size: 14px; vertical-align: top; }
input[type=number], input[type=text], select, textarea {
  font-size: 16px; padding: 6px; margin: 4px 0; width: 100%;
  box-sizing: border-box; }
button { background: #1a5fb4; color: #fff; border: 0; border-radius: 6px;
         padding: 10px 18px; font-size: 16px; cursor: pointer; }
.badge { display: inline-block; background: #eef; border-radius: 4px;
         padding: 1px 7px; font-size: 12px; margin-right: 4px; }
.ev { color: #555; font-size: 13px; }
a { color: #1a5fb4; }
.rateform { display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
            margin-top: 10px; border-top: 1px solid #eee; padding-top: 10px; }
.rateform input[type=number] { width: 76px; margin: 0; }
.rateform select { width: auto; margin: 0; }
.rateform label { font-size: 14px; color: #444; }
.rateform button { padding: 7px 14px; font-size: 14px; }
.backlink { display: inline-block; margin: 2px 0 6px; font-size: 15px; }
"""


def page(title: str, body: str) -> bytes:
    doc = f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title><style>{PAGE_CSS}</style></head>
<body><header><a href="/">好みの小説を探す</a></header>
<main>{body}</main></body></html>"""
    return doc.encode()


def login_page(err: str = "") -> bytes:
    msg = f'<p style="color:#c00">{esc(err)}</p>' if err else ""
    return page("ログイン", f"""
<div class="card"><h3>ログイン</h3>{msg}
<form method="post" action="/login">
<input type="password" name="password" placeholder="パスワード">
<button type="submit">入る</button></form></div>""")


def index_page() -> bytes:
    rows = q("""
        select w.id, w.title, w.author, w.site_id, w.is_candidate,
               p.absolute_mean, p.personal_score, r.score,
               a.analysis_no, a.status, w.episodes_total,
               r.use_for, r.is_anchor
        from works w
        left join lateral (
          select absolute_mean, personal_score from predictions
          where work_id = w.id order by computed_at desc, id desc limit 1
        ) p on true
        left join ratings r on r.work_id = w.id and r.user_key = 'owner'
        left join lateral (
          select analysis_no, status from analyses
          where work_id = w.id order by analysis_no desc limit 1
        ) a on true
        order by p.absolute_mean desc nulls last, w.id""")
    cards = []
    for (wid, title, author, site, is_cand, abs_mean, personal, my_score,
         ano, astatus, eps_total, my_use, my_anchor) in rows:
        badges = []
        if is_cand:
            badges.append('<span class="badge">候補</span>')
        badges.append(f'<span class="badge">{esc(SITE_NAMES.get(site, site))}</span>')
        if ano:
            st = "分析済み" if astatus == "done" else "分析失敗"
            badges.append(f'<span class="badge">{st}（{ano}回目）</span>')
        else:
            badges.append('<span class="badge">未分析</span>')
        mine = (f'自分の評価：{fmt(my_score, 1)}' if my_score is not None
                else '自分の評価：まだ')
        cur = fmt(my_score, 1) if my_score is not None else ""
        sel_l = " selected" if (my_use or "learn") == "learn" else ""
        sel_v = " selected" if my_use == "validate" else ""
        chk = " checked" if my_anchor else ""
        cards.append(f"""
<div class="card"><h3><a href="/work?id={wid}">{esc(title)}</a></h3>
<div class="meta">{esc(author or '')} / 全{esc(eps_total or '?')}話</div>
<div>{''.join(badges)}</div>
<div>絶対評価 <span class="score">{fmt(abs_mean)}</span>
 / 個人予測 {fmt(personal)} / {mine}</div>
<form class="rateform" method="post" action="/rate">
<input type="hidden" name="work_id" value="{wid}">
<input type="hidden" name="next" value="/">
<label>点数 <input type="number" name="score" step="0.5" min="0" max="10"
 value="{esc(cur)}" required></label>
<label>使い道 <select name="use_for">
<option value="learn"{sel_l}>学習に使う</option>
<option value="validate"{sel_v}>検証用</option>
</select></label>
<label><input type="checkbox" name="is_anchor" value="1"{chk}
 style="width:auto"> 基準作品</label>
<button type="submit">評価を保存</button>
</form></div>""")
    body = f"<p class='meta'>全{len(rows)}件（絶対評価の高い順）</p>" + "".join(cards)
    return page("候補一覧", body)


def work_page(work_id: int) -> bytes:
    w = q1("select id, title, author, site_id, url, synopsis, episodes_total,"
           " is_candidate from works where id = %s", (work_id,))
    if not w:
        return page("見つかりません", "<div class='card'>作品がありません</div>")
    (_, title, author, site, url, synopsis, eps_total, _is_cand) = w
    parts = ["<a class='backlink' href='/'>← 一覧へ戻る</a>",
             f"<div class='card'><h3>{esc(title)}</h3>"
             f"<div class='meta'>{esc(author or '')} / "
             f"{esc(SITE_NAMES.get(site, site))} / 全{esc(eps_total or '?')}話</div>"
             f"<p><a href='{esc(url)}' target='_blank' rel='noopener'>作品ページを開く</a></p>"]
    if synopsis:
        parts.append(f"<p class='ev'>{esc(synopsis)[:600]}</p>")
    parts.append("</div>")

    a = q1("select id, analysis_no, model, status, error, episodes_read,"
           " episodes_held, legacy from analyses where work_id = %s"
           " order by analysis_no desc limit 1", (work_id,))
    if a:
        (aid, ano, model, status, error, eps_read, eps_held, legacy) = a
        legacy = as_json(legacy)
        parts.append("<div class='card'>")
        parts.append(f"<h3>分析（{ano}回目）</h3>"
                     f"<div class='meta'>モデル {esc(model or '')} / "
                     f"判定 {esc(eps_read)}話 / 保持 {esc(eps_held)}話 / "
                     f"状態 {esc(status)}</div>")
        if error:
            parts.append(f"<p class='ev'>エラー：{esc(error)}</p>")
        # 移行した旧分析は legacy.analysis の中に入っている
        la = legacy.get("analysis")
        la = la if isinstance(la, dict) else {}
        summary = legacy.get("summary") or la.get("summary")
        appeal = legacy.get("appeal") or la.get("appeal")
        if summary:
            parts.append(f"<p><b>要約</b><br>{esc(summary)}</p>")
        if appeal:
            parts.append(f"<p><b>魅力</b><br>{esc(appeal)}</p>")
        devices = la.get("devices") or legacy.get("devices")
        if devices:
            items = "".join(f"<li>{esc(d)}</li>" for d in devices)
            parts.append(f"<p><b>仕掛け</b></p><ul>{items}</ul>")
        style = la.get("style") or legacy.get("style")
        if isinstance(style, dict) and style:
            rows = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>"
                           for k, v in style.items())
            parts.append("<h4>文体</h4><table>" + rows + "</table>")
        core = q("select item_name, score, not_applicable, sub_scores"
                 " from core_scores where analysis_id = %s order by id", (aid,))
        if core:
            trs = []
            for name, score, na, sub in core:
                sub = as_json(sub)
                val = "該当なし" if na else fmt(score, 1)
                trs.append(f"<tr><td><b>{esc(name)}</b></td><td>{val}</td>"
                           f"<td class='ev'></td></tr>")
                if sub and all(isinstance(v, dict) for v in sub.values()):
                    for sname, sv in sub.items():
                        cnt = ""
                        if sv.get("checked") is not None:
                            cnt = (f"（{esc(sv.get('passed'))}/"
                                   f"{esc(sv.get('checked'))}件）")
                        trs.append(
                            f"<tr><td style='padding-left:22px'>{esc(sname)}"
                            f"{cnt}</td><td>{fmt(sv.get('score'), 1)}</td>"
                            f"<td class='ev'>{esc(sv.get('evidence') or '')}"
                            f"</td></tr>")
                elif sub.get("evidence"):
                    trs.append(f"<tr><td></td><td></td>"
                               f"<td class='ev'>{esc(sub['evidence'])}</td></tr>")
            parts.append("<h4>核の項目</h4><table>"
                         "<tr><th>項目</th><th>点</th><th>根拠</th></tr>"
                         + "".join(trs) + "</table>")
        elems = q("select kind, element_name, share, execution_score, sub_scores"
                  " from element_breakdown where analysis_id = %s"
                  " order by kind desc, share desc nulls last, id", (aid,))
        if elems:
            trs = []
            for kind, name, share, ex, sub in elems:
                sub = as_json(sub)
                kind_jp = "快感要素" if kind == "pleasure" else "内容要素"
                ex_s = fmt(ex, 1) if kind == "pleasure" else "—"
                trs.append(f"<tr><td>{kind_jp}</td><td><b>{esc(name)}</b></td>"
                           f"<td>{fmt(share, 0)}%</td><td>{ex_s}</td>"
                           f"<td class='ev'></td></tr>")
                if sub and all(isinstance(v, dict) for v in sub.values()):
                    for sname, sv in sub.items():
                        trs.append(
                            f"<tr><td></td>"
                            f"<td style='padding-left:22px'>{esc(sname)}</td>"
                            f"<td></td><td>{fmt(sv.get('score'), 1)}</td>"
                            f"<td class='ev'>{esc(sv.get('evidence') or '')}"
                            f"</td></tr>")
                elif sub.get("evidence"):
                    trs.append(f"<tr><td></td><td></td><td></td><td></td>"
                               f"<td class='ev'>{esc(sub['evidence'])}</td></tr>")
            parts.append("<h4>要素分解</h4><table>"
                         "<tr><th>種別</th><th>要素</th><th>割合</th>"
                         "<th>出来</th><th>根拠</th></tr>"
                         + "".join(trs) + "</table>")
        inds = q("select name, value from indicators where analysis_id = %s"
                 " order by id", (aid,))
        if inds:
            trs = "".join(f"<tr><td>{esc(n)}</td><td>{fmt(v, 4)}</td></tr>"
                          for n, v in inds)
            parts.append("<h4>指標</h4><table>" + trs + "</table>")
        parts.append("</div>")

    preds = q("select absolute_mean, absolute_spread, taste_score,"
              " personal_score, computed_at from predictions"
              " where work_id = %s order by computed_at desc, id desc limit 5",
              (work_id,))
    if preds:
        trs = "".join(
            f"<tr><td>{esc(str(cat)[:16])}</td><td>{fmt(am)}</td>"
            f"<td>{fmt(sp)}</td><td>{fmt(ts)}</td><td>{fmt(ps)}</td></tr>"
            for am, sp, ts, ps, cat in preds)
        parts.append("<div class='card'><h3>予測の履歴</h3><table>"
                     "<tr><th>日時</th><th>絶対評価</th><th>幅</th>"
                     "<th>好み</th><th>個人予測</th></tr>"
                     + trs + "</table></div>")

    r = q1("select score, use_for, is_anchor, note from ratings"
           " where work_id = %s and user_key = 'owner'", (work_id,))
    cur_score = fmt(r[0], 1) if r else ""
    cur_use = r[1] if r else "learn"
    cur_anchor = bool(r[2]) if r else False
    cur_note = r[3] if r and r[3] else ""
    sel_learn = " selected" if cur_use == "learn" else ""
    sel_val = " selected" if cur_use == "validate" else ""
    chk = " checked" if cur_anchor else ""
    parts.append(f"""
<div class="card"><h3>自分の評価</h3>
<form method="post" action="/rate">
<input type="hidden" name="work_id" value="{work_id}">
<label>点数（0〜10）<input type="number" name="score" step="0.5" min="0" max="10"
 value="{esc(cur_score)}" required></label>
<label>使い道
<select name="use_for">
<option value="learn"{sel_learn}>学習に使う</option>
<option value="validate"{sel_val}>検証用（学習に使わない）</option>
</select></label>
<label><input type="checkbox" name="is_anchor" value="1"{chk} style="width:auto">
 基準作品（アタリ）として使う</label>
<label>メモ<input type="text" name="note" value="{esc(cur_note)}"></label>
<button type="submit">評価を保存</button></form></div>""")
    parts.append("<a class='backlink' href='/'>← 一覧へ戻る</a>")
    return page(title, "".join(parts))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # アクセスログを静かにする
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8",
              headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        if not APP_PASSWORD:
            return True
        cookie = self.headers.get("Cookie") or ""
        m = re.search(r"nf_auth=([0-9a-f]+)", cookie)
        return bool(m) and m.group(1) == AUTH_TOKEN

    def _form(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        parsed = urllib.parse.parse_qs(raw)
        return {k: v[0] for k, v in parsed.items()}

    def do_GET(self):
        path = urllib.parse.urlparse(self.path)
        if path.path == "/healthz":
            return self._send(200, b"ok", "text/plain")
        if path.path == "/login":
            return self._send(200, login_page())
        if not self._authed():
            return self._send(302, b"", headers={"Location": "/login"})
        try:
            if path.path == "/":
                return self._send(200, index_page())
            if path.path == "/work":
                qs = urllib.parse.parse_qs(path.query)
                wid = int(qs.get("id", ["0"])[0])
                return self._send(200, work_page(wid))
        except Exception as e:
            return self._send(500, page("エラー", f"<div class='card'>{esc(e)}</div>"))
        return self._send(404, page("404", "<div class='card'>ありません</div>"))

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/login":
            form = self._form()
            if APP_PASSWORD and form.get("password") == APP_PASSWORD:
                return self._send(302, b"", headers={
                    "Location": "/",
                    "Set-Cookie": f"nf_auth={AUTH_TOKEN}; Path=/; HttpOnly;"
                                  " Max-Age=2592000; SameSite=Lax"})
            return self._send(200, login_page("パスワードが違います"))
        if not self._authed():
            return self._send(302, b"", headers={"Location": "/login"})
        if path == "/rate":
            form = self._form()
            try:
                work_id = int(form["work_id"])
                score = float(form["score"])
                if not (0 <= score <= 10):
                    raise ValueError("score out of range")
                use_for = form.get("use_for")
                if use_for not in ("learn", "validate"):
                    use_for = "learn"
                is_anchor = form.get("is_anchor") == "1"
                note = (form.get("note") or "").strip() or None
                q("insert into ratings (user_key, work_id, score, use_for,"
                  " is_anchor, note) values ('owner', %s, %s, %s, %s, %s)"
                  " on conflict (user_key, work_id) do update set"
                  " score = excluded.score, use_for = excluded.use_for,"
                  " is_anchor = excluded.is_anchor,"
                  " note = coalesce(excluded.note, ratings.note),"
                  " rated_at = now()",
                  (work_id, score, use_for, is_anchor, note))
                nxt = form.get("next") or ""
                if not (nxt.startswith("/") and not nxt.startswith("//")):
                    nxt = f"/work?id={work_id}"
                return self._send(302, b"", headers={"Location": nxt})
            except Exception as e:
                return self._send(400, page("エラー",
                                            f"<div class='card'>{esc(e)}</div>"))
        return self._send(404, page("404", "<div class='card'>ありません</div>"))


def main():
    if not DATABASE_URL:
        raise SystemExit("DATABASE_URL が設定されていません")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"listening on {PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
