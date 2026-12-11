"""Durable per-attempt evidence; only audited read transport failures retry."""
import json
from datetime import datetime
from pathlib import Path
import requests
import time

from api_client import APIClient, READ_ENDPOINTS


class RelationshipJournalClient(APIClient):
    def __init__(self, session, directory, *, allow_anonymous=False):
        self.http_session = requests.Session()
        # Reuse TLS connections during long chats, with zero adapter retries.
        adapter = requests.adapters.HTTPAdapter(max_retries=0)
        self.http_session.mount('https://', adapter)
        super().__init__(session.get('user_key'), session.get('session_cookie'), session.get('owner_index'),
                         http_transport=self.http_session,allow_anonymous=allow_anonymous)
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.rows = []
        self.verified = []
        self.reward_responses = []
        self.on_event = None
        self.on_response = None
        self.ledger = self.directory / 'ledger.private.json'

    def on_prepared(self,endpoint,request,payload):
        # Persist the exact allocated seq BEFORE transport, including a crash.
        row=self.rows[-1]
        attempt=self.last_result['attempt_count']
        attempt_prefix=f"{row['prefix']}.attempt-{attempt:02d}"
        row.setdefault('attempts',[]).append(dict(attempt=attempt,prefix=attempt_prefix,
            time=datetime.now().astimezone().isoformat(),status='pending',transport=dict(self.last_result)))
        (self.directory/(attempt_prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        (self.directory/(attempt_prefix+'.wire-request.private.txt')).write_bytes(payload)
        # The legacy paths always describe the final/current wire attempt, so
        # existing recovery readers still match row.transport.request_seq.
        (self.directory/(row['prefix']+'.request.private.pb')).write_bytes(request.SerializeToString())
        (self.directory/(row['prefix']+'.wire-request.private.txt')).write_bytes(payload)
        self.save()

    def on_wire_response(self,endpoint,response):
        # Unfiltered diagnostics stay ONLY in the ignored evidence directory.
        row=self.rows[-1]
        attempt=row['attempts'][-1]
        (self.directory/(attempt['prefix']+'.wire-response.private.txt')).write_bytes(response.content)
        (self.directory/(row['prefix']+'.wire-response.private.txt')).write_bytes(response.content)

    def on_attempt_complete(self,endpoint,metadata):
        row=self.rows[-1]
        attempt=row['attempts'][-1]
        if attempt['attempt']!=metadata['attempt_count'] or row['path']!=endpoint:
            raise RuntimeError('Request attempt evidence does not match the active journal')
        attempt.update(status='returned',decoded=metadata.get('decoded') is True,transport=dict(metadata))
        self.save()

    def save(self):
        self.ledger.write_text(json.dumps(self.rows, indent=2), encoding='utf-8')

    def send_request(self, endpoint, request_proto, response_proto_class, **kwargs):
        prefix = f'{len(self.rows)+1:03d}-{endpoint.strip("/")}'
        row = {'path': endpoint, 'prefix': prefix, 'time': datetime.now().astimezone().isoformat(), 'status': 'pending'}
        self.rows.append(row)
        self.save()
        started = time.monotonic()
        if self.on_event:self.on_event(dict(row))
        request_path = self.directory / (prefix + '.request.private.pb')
        request_path.write_bytes(request_proto.SerializeToString())
        # CapturedAPI supplies retries=1 for all routes. This journal owns the
        # audited exception: at most three transport attempts for READ_ENDPOINTS,
        # each durably recorded before sending. Mutations remain single-send.
        try:
            response = super().send_request(endpoint, request_proto, response_proto_class,
                retries=None if endpoint in READ_ENDPOINTS else 1,delay=kwargs.get('delay',5))
        except Exception as exc:
            row.update(status='raised',exception_type=type(exc).__name__,elapsed_ms=round((time.monotonic()-started)*1000))
            self.save()
            if self.on_event:self.on_event(dict(row))
            raise
        request_path.write_bytes(request_proto.SerializeToString())
        row.update(status='returned', decoded=response is not None,
                   elapsed_ms=round((time.monotonic()-started)*1000),transport=dict(self.last_result))
        if response is not None:
            if endpoint=='/PassReward' and response.newbie_pass_step>0:
                context=getattr(self,'login_context',None)
                if isinstance(context,dict):context['newbie_pass_step']=response.newbie_pass_step
            (self.directory / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString())
            if self.on_response:self.on_response(endpoint,request_proto,response)
            # Retain only responses containing explicitly named reward fields.
            # Read-only inventory queries must not become reward popups.
            if any('reward' in f.name and f.message_type for f, _ in response.ListFields()) or endpoint in ('/DispatchReward','/Attendance'):
                self.reward_responses.append((endpoint,response))
        self.save()
        if self.on_event:self.on_event(dict(row))
        return response

    def close(self):
        self.http_session.close()

    def record_verified(self,event):
        self.verified.append(event)
        (self.directory/'verified-mutations.private.json').write_text(
            json.dumps(self.verified,ensure_ascii=False,indent=2),encoding='utf-8')
