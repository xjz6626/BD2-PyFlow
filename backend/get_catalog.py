"""Download the current Windows Addressables catalog using the client protocol."""
import argparse
import base64
import json
import time
from pathlib import Path

import requests

from config import APP_VERSION, BUNDLE_VERSION, get_default_headers
from protos_pb2 import MaintenanceInfoRequest, MaintenanceInfoResponse

CDN_BASE_URL = 'https://dl.bd2.pmang.cloud/ServerData'


def get_maintenance_status(*, app_version=None, bundle_version=None):
    # A scan describes the installed client, which may be newer than the
    # process's active content. Never label old headers as a new-client check.
    app_version = APP_VERSION if app_version is None else app_version
    bundle_version = BUNDLE_VERSION if bundle_version is None else bundle_version
    request = MaintenanceInfoRequest(seq=int(time.time()), market_type=4,
                                     version=app_version, bundle_version=bundle_version)
    headers = get_default_headers()
    headers.update(b2_app_version=app_version, b2_bundle_version=bundle_version)
    response = requests.put('https://mt.bd2.pmang.cloud/MaintenanceInfo',
        data=base64.b64encode(request.SerializeToString()), headers=headers,
        timeout=(10, 25))
    response.raise_for_status()
    envelope = response.json()
    if envelope.get('errorType') != 0:
        raise RuntimeError('MaintenanceInfo failed: ' + str(envelope.get('errorType')))
    decoded = MaintenanceInfoResponse.FromString(base64.b64decode(envelope['data']))
    return decoded


def get_resource_version():
    version = get_maintenance_status().market_info.bundle_version
    if not version or not version.replace('.', '').isdigit():
        raise ValueError('Invalid resource version returned by MaintenanceInfo')
    return version


def download_catalog(output_path):
    version = get_resource_version()
    url = f'{CDN_BASE_URL}/StandaloneWindows64/HD/{version}/catalog_alpha.json'
    response = requests.get(url, timeout=(10, 60))
    response.raise_for_status()
    catalog = response.json()
    if not isinstance(catalog, dict) or 'm_LocatorId' not in catalog:
        raise ValueError('The response is not an Addressables catalog')
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    return {'version': version, 'url': url, 'output_path': str(output_path),
            'locator_id': catalog['m_LocatorId'], 'bytes': len(response.content)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).with_name('catalog.json'))
    arguments = parser.parse_args()
    print(json.dumps(download_catalog(arguments.output), ensure_ascii=False, indent=2))
