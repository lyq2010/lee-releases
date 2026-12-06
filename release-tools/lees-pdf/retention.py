"""Keep only the latest PDF version in COS and R2, scoped to PDF release keys."""
import json
import os
import re
import urllib.parse
import urllib.request

VERSION = re.compile(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)')
INVENTORY_LIMIT = 10_000


def release_names(version):
    windows = f'liye-pdf-{version}-windows-x86_64'
    mac = f'liye-pdf-{version}-darwin-aarch64'
    return {
        '', 'release-manifest.json', 'release-notes.txt', 'SHA256SUMS',
        windows + '-setup.exe', windows + '-setup.exe.sig', windows + '-publisher.cer',
        windows + '-runtime.json', windows + '-NOTICES.txt',
        mac + '.app.tar.gz', mac + '.app.tar.gz.sig', mac + '.dmg',
        mac + '-runtime.json', mac + '-NOTICES.txt',
    }


def old_assets(keys, version, prefix=''):
    if not VERSION.fullmatch(version):
        raise RuntimeError('Invalid current PDF release version')
    current = tuple(map(int, version.split('.')))
    root = prefix.strip('/')
    root = (root + '/' if root else '') + 'liye-pdf/releases/'
    old = []
    for key in keys:
        if key == root or not key.startswith(root):
            continue
        directory, separator, name = key[len(root):].partition('/')
        if not separator or not VERSION.fullmatch(directory) or name not in release_names(directory):
            raise RuntimeError('Unexpected PDF release key; refuse cleanup')
        asset_version = tuple(map(int, directory.split('.')))
        if asset_version > current:
            raise RuntimeError('Mirror contains a newer release; refuse cleanup')
        if asset_version < current:
            old.append(key)
    return sorted(set(old))


def inventory(keys, version, prefix, required):
    keys = set(keys)
    qualified = {f'{prefix}/{key}' if prefix else key for key in required}
    if not qualified.issubset(keys):
        raise RuntimeError('Current PDF release is incomplete in the mirror inventory')
    return old_assets(keys, version, prefix)


def api(method, path, params=None):
    url = 'https://api.cloudflare.com/client/v4' + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, method=method, headers={'Authorization': 'Bearer ' + os.environ['CF_API_TOKEN']})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    if not data.get('success'):
        raise RuntimeError('R2 API operation failed')
    return data


def cos_keys(client, bucket, prefix):
    keys, marker, seen = [], '', set()
    while True:
        page = client.list_objects(Bucket=bucket, Prefix=prefix, Marker=marker, MaxKeys=1000)
        rows = page.get('Contents', [])
        keys.extend(item['Key'] for item in rows)
        if len(keys) > INVENTORY_LIMIT:
            raise RuntimeError('COS PDF inventory exceeds limit')
        if str(page.get('IsTruncated', 'false')).lower() != 'true':
            return keys
        next_marker = page.get('NextMarker') or (rows[-1]['Key'] if rows else None)
        if not next_marker or next_marker in seen:
            raise RuntimeError('Invalid COS pagination')
        marker = next_marker
        seen.add(marker)


def r2_keys(path):
    keys, seen, params = [], set(), {'prefix': 'liye-pdf/releases/', 'per_page': 1000}
    while True:
        page = api('GET', path, params)
        rows = page.get('result')
        if not isinstance(rows, list):
            raise RuntimeError('Invalid R2 object inventory')
        keys.extend(item['key'] for item in rows)
        if len(keys) > INVENTORY_LIMIT:
            raise RuntimeError('R2 PDF inventory exceeds limit')
        info = page.get('result_info') or {}
        if not info.get('is_truncated'):
            return keys
        cursor = info.get('cursor')
        if not cursor or cursor in seen:
            raise RuntimeError('Invalid R2 pagination')
        seen.add(cursor)
        params['cursor'] = cursor


def prune(version, cos_base, required, check_pointers):
    from qcloud_cos import CosConfig, CosS3Client
    client = CosS3Client(CosConfig(Region=os.environ['TENCENT_COS_REGION'], SecretId=os.environ['TENCENT_COS_SECRET_ID'], SecretKey=os.environ['TENCENT_COS_SECRET_KEY'], Scheme='https'))
    bucket = os.environ['TENCENT_COS_BUCKET']
    prefix = urllib.parse.urlsplit(cos_base).path.strip('/')
    root = (prefix + '/' if prefix else '') + 'liye-pdf/releases/'
    cos_old = inventory(cos_keys(client, bucket, root), version, prefix, required)
    account = os.environ.get('CF_ACCOUNT_ID')
    if not account:
        accounts = api('GET', '/accounts')['result']
        if len(accounts) != 1:
            raise RuntimeError('Choose CF_ACCOUNT_ID explicitly')
        account = accounts[0]['id']
    path = f'/accounts/{urllib.parse.quote(account, safe="")}/r2/buckets/{urllib.parse.quote(os.environ["R2_BUCKET"], safe="")}/objects'
    r2_old = inventory(r2_keys(path), version, '', required)
    # Enumerate and validate both complete plans before deleting either source.
    check_pointers()
    for key in cos_old:
        client.delete_object(Bucket=bucket, Key=key)
    if r2_old and cos_old:
        check_pointers()
    for key in r2_old:
        api('DELETE', path + '/' + urllib.parse.quote(key, safe=''))
    remaining_cos = inventory(cos_keys(client, bucket, root), version, prefix, required)
    remaining_r2 = inventory(r2_keys(path), version, '', required)
    if remaining_cos or remaining_r2:
        raise RuntimeError('Old PDF versions remain after cleanup')
    print(f'PDF latest-only retention verified: {version}; COS {len(cos_old)}, R2 {len(r2_old)} old objects removed')
