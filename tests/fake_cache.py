"""MariaDB と同じメソッドを持つ擬似保存先（SQLite を廃止したあとのテスト用）。

本物の MariaDBCache と同じ公開メソッドだけを持ち、中身は dict。
`baton.mariadb` をここに差し替えて、保存先のある環境と同じ経路を試す。
"""
import json
import time


class FakeCacheStore:
    def __init__(self, baton):
        self.baton = baton
        self.index = {}        # session_id -> backend
        self._sessions = {}    # backend -> {id: item}
        self._projects = {}    # backend -> {id: item}
        self._messages = {}    # session_id -> {"rows": {id: (id, created, payload)}, "at": int}
        self._gone = {}        # session_id -> 印を付けた時刻

    # --- 索引 ---
    def session_backend_load(self):
        return dict(self.index)

    def session_backend_note(self, session_id, backend):
        self.index[str(session_id)] = str(backend)
        self._gone.pop(str(session_id), None)
        while len(self.index) > self.baton.COLDSTART_INDEX_MAX:
            self.index.pop(next(iter(self.index)))

    def forget_session(self, session_id, keep_messages=False):
        sid = str(session_id)
        for name in list(self._sessions):
            (self._sessions[name] or {}).pop(sid, None)
        self.index.pop(sid, None)
        if keep_messages:
            self._gone[sid] = int(time.time())
        else:
            self._messages.pop(sid, None)
            self._gone.pop(sid, None)

    def is_gone(self, session_id):
        return str(session_id) in self._gone

    # --- 一覧 ---
    def sessions(self, name, params=None):
        items = list((self._sessions.get(str(name or "")) or {}).values())
        items.sort(key=lambda x: (x.get("time") or {}).get("updated") or 0, reverse=True)
        items = items[:self.baton.COLDSTART_SESSION_CACHE_MAX]
        return self.baton._cache_filter_sessions(items, params)

    def put_sessions(self, name, items):
        name = str(name or "")
        merged = dict(self._sessions.get(name) or {})
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                merged[item["id"]] = item
        ordered = sorted(merged.values(),
                         key=lambda x: (x.get("time") or {}).get("updated") or 0,
                         reverse=True)
        self._sessions[name] = {item["id"]: item
                                for item in ordered[:self.baton.COLDSTART_SESSION_CACHE_MAX]}

    def set_archived(self, name, session_id, archived):
        item = (self._sessions.get(str(name or "")) or {}).get(str(session_id))
        if item is None:
            return
        updated = self.baton._cache_item_with_archived(item, archived)
        if updated is not None:
            item.update(updated)

    def projects(self, name):
        items = list(self._projects.get(str(name or "")).values())
        items.sort(key=lambda item: str(item.get("id") or ""))
        return items

    def put_projects(self, name, items):
        rows = {item["id"]: item for item in items
                if isinstance(item, dict) and item.get("id")}
        if rows:
            self._projects[str(name or "")] = rows

    # --- 会話 ---
    def messages_put(self, session_id, messages, at=None):
        # 本物と同じく (message, payload) の組と生のメッセージの両方を受け取る。
        rows = {}
        for entry in messages or []:
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                message, payload = entry
            elif isinstance(entry, dict):
                message, payload = entry, self.baton._message_payload(entry)
            else:
                continue
            if isinstance(message, dict) and message.get("id"):
                rows[message["id"]] = (message["id"],
                                       self.baton._message_created(message), payload)
        if not rows:
            return
        key = str(session_id)
        stored = dict((self._messages.get(key) or {}).get("rows") or {})
        stored.update(rows)
        kept = sorted(stored.values(), key=lambda r: (r[1], r[0]), reverse=True)
        kept = kept[:self.baton.MESSAGE_DISK_MAX]
        self._messages[key] = {"rows": {row[0]: row for row in kept},
                               "at": int(at or time.time())}
        self._gone.pop(key, None)
        self.prune(time.time())

    def messages_get(self, session_id):
        entry = self._messages.get(str(session_id))
        rows = sorted((entry or {}).get("rows", {}).values(),
                      key=lambda r: (r[1], r[0]), reverse=True)
        messages = []
        for _mid, _created, payload in rows:
            try:
                item = json.loads(payload)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("id"):
                messages.append(item)
        if not messages:
            return None
        return {"messages": messages, "at": (entry or {}).get("at") or 0}

    def prune(self, now):
        if len(self._messages) <= self.baton.MESSAGE_DISK_SESSIONS:
            return
        order = sorted(self._messages,
                       key=lambda sid: (self._messages[sid].get("at") or 0), reverse=True)
        for sid in order[self.baton.MESSAGE_DISK_SESSIONS:]:
            self._messages.pop(sid, None)
        for sid in list(self._gone):
            if sid not in self._messages:
                self._gone.pop(sid, None)
