"""Bounded in-process duplicate submission suppression; SQL remains authoritative."""
from collections import OrderedDict
import hashlib
import json
import threading

class ObservationSink:

    def __init__(self, capacity=8192):
        self.capacity = capacity
        self.known = OrderedDict()
        self.lock = threading.Lock()

    def key(self, path, row):
        value = {k: v for k, v in row.items() if k not in {'first_seen_at', 'received_at', 'observation_id'}}
        raw = value.get('raw_payload')
        if isinstance(raw, dict):
            source_row = raw.get('source_row', raw)
            if isinstance(source_row, dict):
                # Receipt time is evidence of capture, not a change in the FOMC decision.
                source_row = {k: v for k, v in source_row.items() if k != 'first_captured_at'}
            value['raw_payload'] = {'source_row': source_row}
        return hashlib.sha256((path + json.dumps(value, sort_keys=True, separators=(',', ':'), default=str, allow_nan=False)).encode()).hexdigest()

    def write(self, client, path, rows):
        pending = []
        seen = set()
        for row in rows:
            key = self.key(path, row)
            with self.lock:
                known = key in self.known
            if not known and key not in seen:
                pending.append((key, row))
                seen.add(key)
        inserted = 0
        for offset in range(0, len(pending), 1000):
            batch = pending[offset:offset + 1000]
            response = client.post(path, [row for key, row in batch])
            response.raise_for_status()
            inserted += response.json().get('inserted', 0)
            with self.lock:
                for key, row in batch:
                    self.known[key] = True
                    self.known.move_to_end(key)
                while len(self.known) > self.capacity:
                    self.known.popitem(last=False)
        return (inserted, len(pending))
OBSERVATION_SINK = ObservationSink()
