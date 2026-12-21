"""LinkedIn Videos + Posts adapter; all network calls use the injected transport.

The gateway must bind target['author'] to the authenticated OIDC member, require
explicit publish consent and call preflight with actual local media metadata.
This adapter supports organic member posts, not organizations or sponsored ads.
Every external effect is fenced by transport.mark_write immediately before it.
No retries or sleep occur here; uncertain writes belong in manual review.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import quote, urlsplit

from provider_common import ProviderError

API = 'https://api.linkedin.com/rest'
PERSON = re.compile(r'urn:li:person:[A-Za-z0-9_-]{1,128}')
VIDEO = re.compile(r'urn:li:video:[A-Za-z0-9_-]{1,128}')
POST = re.compile(r'urn:li:(?:share|ugcPost):[0-9]{1,40}')
MAX_BYTES = 500_000_000
MIN_BYTES = 75_000
MAX_PARTS = 256
RESERVED = frozenset('\\|{}@[]()<>#*_~')


def _text(value, label, limit, required=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ProviderError(label + ' is invalid or too long')
    value = value.strip()
    if required and not value:
        raise ProviderError(label + ' is required')
    if any(ord(ch) < 32 and ch not in '\n\r\t' for ch in value) or '\x7f' in value:
        raise ProviderError(label + ' contains unsupported control characters')
    return value


def _version(value=None):
    value = os.getenv('LINKEDIN_API_VERSION', '') if value is None else value
    if not isinstance(value, str) or not re.fullmatch(r'20[0-9]{2}(?:0[1-9]|1[0-2])', value):
        raise ProviderError('Configure LINKEDIN_API_VERSION as a supported YYYYMM version')
    return value


def _headers(version):
    return {'LinkedIn-Version': _version(version), 'X-Restli-Protocol-Version': '2.0.0'}


def _author(target):
    if not isinstance(target, dict) or not isinstance(target.get('author'), str) or not PERSON.fullmatch(target['author']):
        raise ProviderError('Select the verified LinkedIn member target; organization posting is not enabled')
    return target['author']


def _plain(value):
    return ''.join('\\' + ch if ch in RESERVED else ch for ch in value)


def _tags(value):
    raw = _text(value, 'LinkedIn hashtags', 2400)
    if not raw:
        return []
    tags = []
    for word in raw.replace(',', ' ').split():
        word = word[1:] if word.startswith(('#', '＃')) else word
        if not 1 <= len(word) <= 80 or any(ch != '_' and unicodedata.category(ch)[0] not in {'L', 'M', 'N'} for ch in word):
            raise ProviderError('Use plain LinkedIn hashtags separated by spaces or commas')
        if word not in tags:
            tags.append(word)
    if len(tags) > 30:
        raise ProviderError('Use at most 30 LinkedIn hashtags in this studio')
    return tags


def _metadata(metadata, target):
    _author(target)
    if not isinstance(metadata, dict):
        raise ProviderError('LinkedIn metadata must be an object')
    if 'author' in metadata or 'owner' in metadata:
        raise ProviderError('LinkedIn authors must come from the verified connection target')
    visibility = metadata.get('visibility')
    if visibility not in ('PUBLIC', 'CONNECTIONS'):
        raise ProviderError('Explicitly choose PUBLIC or CONNECTIONS visibility for LinkedIn')
    title = _text(metadata.get('title', ''), 'LinkedIn title', 200, required=True)
    description = _text(metadata.get('description', ''), 'LinkedIn description', 3000)
    tags = _tags(metadata.get('hashtags', ''))
    text = _plain(description or title)
    if tags:
        text += '\n\n' + ' '.join('{hashtag|\\#|' + _plain(tag) + '}' for tag in tags)
    # The studio applies a conservative encoded-text bound. It is an app limit,
    # not a claim that all future LinkedIn products use an identical limit.
    if len(text.encode('utf-16-le')) // 2 > 3000:
        raise ProviderError('LinkedIn commentary and hashtags exceed the studio limit of 3000 encoded characters')
    return {'title': title, 'description': description, 'hashtags': ' '.join('#'+t for t in tags),
            'visibility': visibility, 'commentary': text}


def preflight(metadata, target, media):
    """Validate approved metadata against actual probed MP4 metadata, offline."""
    value = _metadata(metadata, target)
    _version()
    if not isinstance(media, dict):
        raise ProviderError('LinkedIn media information is required')
    size, duration, fmt = media.get('size'), media.get('duration'), media.get('format')
    if not isinstance(size, int) or isinstance(size, bool) or not MIN_BYTES <= size <= MAX_BYTES:
        raise ProviderError('LinkedIn pilot videos must be between 75000 and 500000000 bytes')
    if (not isinstance(duration, (int, float)) or isinstance(duration, bool)
            or not math.isfinite(duration) or not 3 <= duration <= 1800):
        raise ProviderError('LinkedIn pilot video duration must be between 3 and 1800 seconds')
    if not isinstance(fmt, str) or 'mp4' not in fmt.lower().split(','):
        raise ProviderError('LinkedIn requires an MP4 video in this release')
    return value


def _response(response, expected, label, object_required=True):
    if not isinstance(response, dict) or response.get('status') not in expected:
        raise ProviderError(label + ' did not return the expected success status')
    data = response.get('data')
    if object_required and not isinstance(data, dict):
        raise ProviderError(label + ' returned an invalid response')
    return data


def _header(response, name):
    headers = response.get('headers', {})
    if not isinstance(headers, dict):
        raise ProviderError('LinkedIn returned invalid response headers')
    values = [str(value).strip() for key, value in headers.items() if str(key).lower() == name.lower()]
    if len(values) != 1:
        raise ProviderError('LinkedIn response is missing its required identifier')
    return values[0]


def _upload_url(value):
    if not isinstance(value, str) or len(value) > 8192 or any(ord(ch) <= 32 for ch in value):
        raise ProviderError('LinkedIn returned an unsafe upload URL')
    try:
        url = urlsplit(value)
        valid = (url.scheme == 'https' and url.hostname == 'www.linkedin.com'
                 and url.port in (None, 443) and not url.username and not url.password
                 and not url.fragment and (url.path.startswith('/dms-uploads/') or url.path.startswith('/dms-mpf-uploads/')))
    except ValueError:
        valid = False
    if not valid:
        raise ProviderError('LinkedIn returned an unsupported upload endpoint')
    return value


def _parts(instructions, size):
    if not isinstance(instructions, list) or not 1 <= len(instructions) <= MAX_PARTS:
        raise ProviderError('LinkedIn returned invalid upload instructions')
    expected, parts = 0, []
    for instruction in instructions:
        if not isinstance(instruction, dict):
            raise ProviderError('LinkedIn returned invalid upload instructions')
        first, last = instruction.get('firstByte'), instruction.get('lastByte')
        if (not isinstance(first, int) or isinstance(first, bool) or not isinstance(last, int)
                or isinstance(last, bool) or first != expected or last < first or last >= size):
            raise ProviderError('LinkedIn upload byte ranges do not match the complete file')
        parts.append((_upload_url(instruction.get('uploadUrl')), first, last-first+1))
        expected = last + 1
    if expected != size:
        raise ProviderError('LinkedIn upload byte ranges do not cover the complete file')
    return parts


def _result(state, checkpoint, detail, remote_id=None, url=''):
    return {'state': state, 'checkpoint': checkpoint, 'remote_id': remote_id or checkpoint.get('video', ''),
            'url': url, 'detail': detail}


def start(path, metadata, target, token, transport):
    """Initialize, upload exact provider ranges, and finalize; never create a post."""
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.suffix.lower() != '.mp4':
        raise ProviderError('A completed local MP4 is required for LinkedIn')
    size = path.stat().st_size
    if not MIN_BYTES <= size <= MAX_BYTES:
        raise ProviderError('LinkedIn pilot videos must be between 75000 and 500000000 bytes')
    author, version = _author(target), _version()
    approved = _metadata(metadata, target)
    headers = _headers(version)
    transport.mark_write()
    response = transport.json('POST', API+'/videos?action=initializeUpload', token=token, headers=headers,
        json_body={'initializeUploadRequest': {'owner': author, 'fileSizeBytes': size,
                   'uploadCaptions': False, 'uploadThumbnail': False}})
    value = _response(response, {200}, 'LinkedIn upload initialization').get('value')
    if not isinstance(value, dict) or not isinstance(value.get('video'), str) or not VIDEO.fullmatch(value['video']):
        raise ProviderError('LinkedIn upload initialization did not return a video identifier')
    upload_token = value.get('uploadToken')
    if not isinstance(upload_token, str) or len(upload_token) > 16384:
        raise ProviderError('LinkedIn returned an invalid upload session')
    expires = value.get('uploadUrlsExpireAt')
    if not isinstance(expires, int) or isinstance(expires, bool) or expires <= int(time.time()*1000):
        raise ProviderError('LinkedIn upload URLs are expired or invalid')
    instructions = _parts(value.get('uploadInstructions'), size)
    etags = []
    for upload_url, first, length in instructions:
        if path.stat().st_size != size:
            raise ProviderError('The approved LinkedIn video changed during upload')
        transport.mark_write()
        response = transport.upload('PUT', upload_url, path, token=None, offset=first, length=length,
                                    headers={'Content-Type': 'application/octet-stream'})
        _response(response, {200, 201}, 'LinkedIn video part upload', object_required=False)
        etag = _header(response, 'etag')
        if etag.startswith('"') and etag.endswith('"'):
            etag = etag[1:-1]
        if not etag or len(etag) > 8192 or any(ord(ch) < 32 for ch in etag) or etag.startswith('W/'):
            raise ProviderError('LinkedIn video part did not return a usable ETag')
        etags.append(etag)
    transport.mark_write()
    response = transport.json('POST', API+'/videos?action=finalizeUpload', token=token, headers=headers,
        json_body={'finalizeUploadRequest': {'video': value['video'], 'uploadToken': upload_token,
                                            'uploadedPartIds': etags}})
    _response(response, {200}, 'LinkedIn upload finalization', object_required=False)
    checkpoint = {'provider': 'linkedin', 'phase': 'video_processing', 'version': version,
                  'author': author, 'video': value['video'], 'metadata': approved}
    return _result('processing', checkpoint, 'Video uploaded to LinkedIn; waiting for media processing before post creation.')


def poll(checkpoint, target, token, transport):
    """One video read and, only when available, one fenced Posts create action."""
    if not isinstance(checkpoint, dict) or checkpoint.get('provider') != 'linkedin':
        raise ProviderError('LinkedIn processing checkpoint is invalid')
    author = _author(target)
    if checkpoint.get('author') != author:
        raise ProviderError('LinkedIn target changed; review the approved publishing job')
    phase = checkpoint.get('phase')
    if phase == 'published':
        remote = checkpoint.get('post')
        if not isinstance(remote, str) or not POST.fullmatch(remote):
            raise ProviderError('LinkedIn completed checkpoint is invalid')
        return _result('published', checkpoint, 'LinkedIn accepted the post; public visibility has not been read back.',
                       remote_id=remote, url='https://www.linkedin.com/feed/update/'+remote+'/')
    if phase != 'video_processing' or not isinstance(checkpoint.get('video'), str) or not VIDEO.fullmatch(checkpoint['video']):
        raise ProviderError('LinkedIn processing checkpoint is invalid')
    headers = _headers(checkpoint.get('version'))
    approved = _metadata(checkpoint.get('metadata'), target)
    response = transport.json('GET', API+'/videos/'+quote(checkpoint['video'], safe=''), token=token, headers=headers)
    data = _response(response, {200}, 'LinkedIn video status')
    if data.get('id') not in (None, checkpoint['video']) or data.get('owner') not in (None, author):
        raise ProviderError('LinkedIn video ownership does not match the approved target')
    status = data.get('status')
    if status in ('PROCESSING', 'WAITING_UPLOAD'):
        return _result('processing', checkpoint, 'LinkedIn is still processing the uploaded video.')
    if status == 'PROCESSING_FAILED':
        return _result('failed', checkpoint, 'LinkedIn could not process the uploaded video. No post was created.')
    if status != 'AVAILABLE':
        return _result('review', checkpoint, 'LinkedIn returned an unrecognized video state. Inspect the provider account before continuing.')
    if data.get('owner') != author:
        raise ProviderError('LinkedIn did not confirm video ownership before post creation')
    body = {'author': author, 'commentary': approved['commentary'], 'visibility': approved['visibility'],
            'distribution': {'feedDistribution': 'MAIN_FEED', 'targetEntities': [], 'thirdPartyDistributionChannels': []},
            'content': {'media': {'title': approved['title'], 'id': checkpoint['video']}},
            'lifecycleState': 'PUBLISHED', 'isReshareDisabledByAuthor': False}
    transport.mark_write()
    response = transport.json('POST', API+'/posts', token=token, headers=headers, json_body=body)
    _response(response, {201}, 'LinkedIn post creation', object_required=False)
    post_id = _header(response, 'x-restli-id')
    if not POST.fullmatch(post_id):
        raise ProviderError('LinkedIn accepted a post but returned an invalid identifier; inspect the account before any retry')
    completed = {**checkpoint, 'phase': 'published', 'post': post_id}
    return _result('published', completed, 'LinkedIn accepted the post; public visibility has not been read back.',
                   remote_id=post_id, url='https://www.linkedin.com/feed/update/'+post_id+'/')
