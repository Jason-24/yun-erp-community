"""Thread-safe, persisted image progress. Counts completed images, never fake bytes."""
import copy
import threading
from datetime import datetime, timezone


def image_event(callback, status, message, url=None, **details):
    if callback:
        callback({'status': status, 'message': message, **({'url': url} if url else {}), **details})


class ImagePublishProgress:
    TERMINAL = frozenset(('uploaded', 'reused', 'referenced', 'hosted', 'failed'))

    def __init__(self, urls, storage_type, callback):
        self.callback = callback
        self.lock = threading.Lock()
        self.rows = {url: {'index': index + 1, 'sourceUrl': '' if url.startswith('data:') else url,
                          'status': 'waiting', 'message': '等待处理'}
                     for index, url in enumerate(sorted(urls))}
        self.state = {'status': 'processing', 'storage': storage_type,
                      'startedAt': self.now(), 'finishedAt': None}
        self._emit()

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def _emit(self):
        if not self.callback:
            return
        items = list(self.rows.values())
        counts = {status: sum(row['status'] == status for row in items) for status in self.TERMINAL}
        snapshot = {**self.state, **counts, 'total': len(items), 'completed': sum(counts.values()),
                    'items': copy.deepcopy(items)}
        self.callback(snapshot)

    def update(self, source, event):
        with self.lock:
            row = self.rows[source]
            if row['status'] in self.TERMINAL and event['status'] != 'failed':
                return
            row.update(status=event['status'], message=event['message'])
            row.setdefault('startedAt', self.now())
            if event.get('url'):
                row['resultUrl'] = event['url']
            if event.get('uploadedAt'):
                row['uploadedAt'] = event['uploadedAt']
            if event['status'] in self.TERMINAL:
                row['finishedAt'] = self.now()
            self._emit()

    def finish(self, errors):
        with self.lock:
            self.state.update(status='failed' if errors else 'completed', finishedAt=self.now(),
                              errors=list(dict.fromkeys(errors)))
            self._emit()
