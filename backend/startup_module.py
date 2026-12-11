"""Evidenced startup information queries, separate from claim/change operations."""
import json
from pathlib import Path
import protos_pb2 as pb

MANIFEST = json.loads(Path(__file__).with_name('startup_routes.json').read_text(encoding='utf-8'))
ROUTES = {route['name']: route for route in MANIFEST['routes']}


class StartupState:
    def __init__(self, client):
        self.client = client

    def query(self, name):
        """Only audited information routes are allowed; seq comes from transport."""
        if name not in ROUTES:
            raise ValueError('Unaudited startup route: ' + name)
        route = ROUTES[name]
        return self.client.send_request(route['path'], getattr(pb, route['request'])(),
                                        getattr(pb, route['response']), retries=1)

    def refresh(self, names=None):
        """Return partial outcomes in client relative order, stopping on auth loss.

        Query rejection does not suppress independent modules. This is a startup
        subset and does not run the client's subsequent UI callbacks or rewards.
        """
        requested = set(ROUTES if names is None else names)
        unknown = requested - ROUTES.keys()
        if unknown:
            raise ValueError('Unaudited startup routes: ' + ', '.join(sorted(unknown)))
        results = {}
        for name in ROUTES:
            if name not in requested:
                continue
            if ROUTES[name]['phase'] == 'after-equipment':
                equipment = self.client.send_request('/EquipInfo', pb.EquipInfoRequest(), pb.EquipInfoResponse, retries=1)
                if equipment is None:
                    results[name] = None
                    break
            results[name] = self.query(name)
            if self.client.last_result.get('http_status') in (401, 403):
                break
        return results
