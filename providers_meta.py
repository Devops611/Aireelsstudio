"""Facebook Page and Instagram professional-account Reels adapters.

Only documented Facebook Login resumable uploads are supported. Transport and
lease/write fencing are supplied by the publisher; this module never sleeps,
retries a write, stores tokens, or uses a user-provided media URL.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit

from provider_common import ProviderError

PROVIDERS = ('facebook', 'instagram')
GRAPH = 'https://graph.facebook.com'
MAX_BYTES = 300_000_000  # Deliberately conservative common pilot cap.
META_VERSION_DEFAULT = 'v27.0'


def api_version(value=None):
    value = os.getenv('META_API_VERSION', META_VERSION_DEFAULT) if value is None else value
    if not isinstance(value, str) or not re.fullmatch(r'v[1-9][0-9]{0,2}\.[0-9]{1,2}', value):
        raise ProviderError('META_API_VERSION must be a version such as v27.0')
    return value


def _id(value, label='Meta target'):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,31}', value):
        raise ProviderError(label + ' identifier is missing or invalid')
    return value


def _provider(provider):
    if provider not in PROVIDERS:
        raise ProviderError('Unsupported Meta publishing provider')
    return provider


def _target(provider, target):
    if not isinstance(target, dict):
        raise ProviderError('Choose a verified Meta publishing destination')
    if provider == 'facebook':
        if target.get('kind', 'page') != 'page':
            raise ProviderError('Facebook Reels can be published only to a Page')
        return {'id': _id(target.get('id') or target.get('page_id'), 'Facebook Page'), 'kind': 'page'}
    if target.get('login') != 'facebook':
        raise ProviderError('Instagram local upload requires the Facebook Login connection and a linked professional account')
    if target.get('kind', 'instagram') != 'instagram':
        raise ProviderError('Choose an Instagram professional-account destination')
    return {'id': _id(target.get('id') or target.get('ig_user_id'), 'Instagram account'),
            'page_id': _id(target.get('page_id'), 'Linked Facebook Page'),
            'kind': 'instagram', 'login': 'facebook'}


def _text(value, name, limit):
    if value is None:
        return ''
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        raise ProviderError(name + ' is invalid or too long')
    return value.strip()


def _boolean(metadata, name, default):
    value = metadata.get(name, default)
    if not isinstance(value, bool):
        raise ProviderError(name + ' must be true or false')
    return value


def _metadata(provider, metadata):
    if not isinstance(metadata, dict):
        raise ProviderError('Publishing metadata is required')
    if metadata.get('visibility') != 'public':
        raise ProviderError('Choose Public visibility explicitly for this Meta destination')
    title = _text(metadata.get('title', ''), 'Title', 255)
    description = _text(metadata.get('description', ''), 'Description', 5000)
    hashtags = _text(metadata.get('hashtags', ''), 'Hashtags', 2200)
    result = {'title': title, 'description': description, 'hashtags': hashtags,
              'visibility': 'public', 'is_ai_generated': _boolean(metadata, 'is_ai_generated', True)}
    if provider == 'instagram':
        caption = '\n\n'.join(part for part in (title, description, hashtags) if part)
        if len(caption) > 2200:
            raise ProviderError('Instagram title, description and hashtags must total at most 2200 characters')
        if len(re.findall(r'(?<!\w)#[\w]+', caption)) > 30:
            raise ProviderError('Instagram captions may contain at most 30 hashtags')
        if len(re.findall(r'(?<!\w)@[A-Za-z0-9_.]+', caption)) > 20:
            raise ProviderError('Instagram captions may contain at most 20 account mentions')
        result.update(caption=caption, share_to_feed=_boolean(metadata, 'share_to_feed', False))
    else:
        combined = '\n\n'.join(part for part in (description, hashtags) if part)
        if len(combined) > 5000:
            raise ProviderError('Facebook description and hashtags exceed the studio limit of 5000 characters')
        result['formatted_description'] = combined
    return result


def _number(media, key):
    value = media.get(key)
    if isinstance(value, bool):
        raise ProviderError('Media inspection is incomplete')
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ProviderError('Media inspection is incomplete') from None
    if not math.isfinite(value) or value <= 0:
        raise ProviderError('Media inspection is incomplete')
    return value


def preflight(provider, metadata, target, media):
    """Validate inspected media and explicit publication choices without I/O."""
    _provider(provider); _target(provider, target)
    result = _metadata(provider, metadata)
    api_version()
    if not isinstance(media, dict):
        raise ProviderError('Inspect the rendered media before publishing')
    duration = _number(media, 'duration')
    width, height, fps = (_number(media, k) for k in ('width', 'height', 'fps'))
    size = _number(media, 'size')
    maximum = 90 if provider == 'facebook' else 900
    if not 3 <= duration <= maximum:
        raise ProviderError('Reel duration must be between 3 and ' + str(maximum) + ' seconds for this provider')
    if size > MAX_BYTES:
        raise ProviderError('This studio Meta upload profile supports videos up to 300 MB')
    if not 24 <= fps <= 60:
        raise ProviderError('The studio Meta upload profile requires 24–60 frames per second')
    if width < 540 or height < 960 or width > 1920 or abs(width / height - 9 / 16) > .01:
        raise ProviderError('The studio Meta upload profile requires a portrait 9:16 video of at least 540×960 pixels')
    if media.get('format') != 'mp4':
        raise ProviderError('The studio Meta upload profile requires an inspected MP4 video')
    if media.get('audio_codec') == 'none':
        raise ProviderError('Meta publishing requires an existing audio track; add audio and render again')
    if media.get('video_codec') not in ('h264', 'hevc') or media.get('audio_codec') != 'aac':
        raise ProviderError('Meta uploads require H.264/HEVC video and AAC audio in this profile')
    if media.get('pixel_format') != 'yuv420p' or media.get('field_order') != 'progressive':
        raise ProviderError('Meta uploads require progressive yuv420p video in this profile')
    if (media.get('audio_profile') != 'LC' or _number(media, 'audio_sample_rate') != 48000
            or _number(media, 'audio_channels') != 2):
        raise ProviderError('Meta uploads require 48 kHz stereo AAC-LC audio in this profile')
    if _number(media, 'audio_bit_rate') < 128000:
        raise ProviderError('Encoded Meta audio is below 128 kbps; render a compatible audio track before publishing')
    return result


def _file(path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ProviderError('The prepared video is unavailable')
    size = path.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ProviderError('The prepared video exceeds the 300 MB Meta upload limit')
    return path, size


def _token(token):
    if not isinstance(token, str) or not token or len(token) > 16384 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ProviderError('Reconnect the Meta account before publishing')
    return token


def _data(response):
    if not isinstance(response, dict) or not isinstance(response.get('status'), int) or not 200 <= response['status'] < 300:
        raise ProviderError('Meta rejected the publishing request')
    data = response.get('data')
    if not isinstance(data, dict):
        raise ProviderError('Meta returned an unexpected publishing response')
    if data.get('error') or data.get('debug_info'):
        raise ProviderError('Meta rejected the publishing request; inspect account permissions and media requirements')
    return data


def _upload_url(value, provider, remote_id, version):
    if not isinstance(value, str) or len(value) > 8192 or re.search(r'[\x00-\x20\x7f\\]', value):
        raise ProviderError('Meta returned an unexpected upload destination')
    try:
        parsed = urlsplit(value)
        valid = (isinstance(value, str) and parsed.scheme == 'https' and parsed.hostname == 'rupload.facebook.com'
                 and parsed.port in (None, 443) and not parsed.username and not parsed.password and not parsed.fragment)
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ProviderError('Meta returned an unexpected upload destination')
    prefix = '/video-upload/' if provider == 'facebook' else '/ig-api-upload/'
    allowed = {prefix + version + '/' + remote_id}
    if provider == 'facebook':
        allowed.add(prefix + remote_id)
    if parsed.path not in allowed:
        raise ProviderError('Meta returned an upload destination for a different video')
    return value


def _call_write(transport, method, url, **kwargs):
    transport.mark_write()
    return _data(transport.json(method, url, **kwargs))


def _upload(transport, url, path, size, token):
    transport.mark_write()
    data = _data(transport.upload('POST', url, path, token=None,
        headers={'Authorization': 'OAuth ' + token, 'offset': '0', 'file_size': str(size),
                 'Content-Type': 'application/octet-stream'}, offset=0, length=size))
    if data.get('success') is not True:
        raise ProviderError('Meta did not acknowledge a complete video upload')


def _result(state, checkpoint, detail, url=''):
    return {'state': state, 'remote_id': checkpoint.get('media_id') or checkpoint['remote_id'],
            'url': url, 'detail': detail, 'checkpoint': dict(checkpoint)}


def start(provider, path, metadata, target, token, transport):
    """Perform the initial upload once; the parent must have called preflight."""
    _provider(provider)
    destination = _target(provider, target)
    meta = _metadata(provider, metadata)
    path, size = _file(path)
    token, version = _token(token), api_version()
    endpoint = GRAPH + '/' + version + '/' + destination['id']
    checkpoint = {'provider': provider, 'version': version, 'target_id': destination['id']}
    if provider == 'facebook':
        opened = _call_write(transport, 'POST', endpoint + '/video_reels', token=token,
                             json_body={'upload_phase': 'start'})
        remote = _id(opened.get('video_id'), 'Facebook video')
        url = _upload_url(opened.get('upload_url'), provider, remote, version)
        _upload(transport, url, path, size, token)
        finished = _call_write(transport, 'POST', endpoint + '/video_reels', token=token,
            json_body={'video_id': remote, 'upload_phase': 'finish', 'video_state': 'PUBLISHED',
                       'title': meta['title'], 'description': meta['formatted_description'],
                       'is_ai_generated': meta['is_ai_generated']})
        if finished.get('success') is not True:
            raise ProviderError('Meta did not acknowledge the Facebook publish request')
        checkpoint.update(remote_id=remote, phase='publishing')
        return _result('processing', checkpoint, 'Facebook accepted the upload; publication status is pending')
    opened = _call_write(transport, 'POST', endpoint + '/media', token=token,
        json_body={'media_type': 'REELS', 'upload_type': 'resumable', 'caption': meta['caption'],
                   'share_to_feed': meta['share_to_feed'], 'is_ai_generated': meta['is_ai_generated']})
    remote = _id(opened.get('id'), 'Instagram container')
    url = _upload_url(opened.get('uri'), provider, remote, version)
    _upload(transport, url, path, size, token)
    checkpoint.update(remote_id=remote, page_id=destination['page_id'], phase='container')
    return _result('processing', checkpoint, 'Instagram uploaded the video; container processing is pending')


def _checkpoint(provider, value, target):
    if not isinstance(value, dict) or value.get('provider') != provider:
        raise ProviderError('Publishing checkpoint is invalid')
    destination = _target(provider, target)
    if value.get('target_id') != destination['id']:
        raise ProviderError('Publishing destination changed; review the existing remote upload')
    if not isinstance(value.get('version'), str):
        raise ProviderError('Publishing checkpoint has no API version')
    checkpoint = {'provider': provider, 'version': api_version(value.get('version')),
                  'target_id': destination['id'], 'remote_id': _id(value.get('remote_id'), 'Remote media'),
                  'phase': value.get('phase')}
    if provider == 'facebook':
        if checkpoint['phase'] not in ('publishing', 'published'):
            raise ProviderError('Facebook publishing checkpoint is invalid')
    else:
        if value.get('page_id') != destination['page_id']:
            raise ProviderError('Linked Page changed; review the existing remote upload')
        checkpoint['page_id'] = destination['page_id']
        if checkpoint['phase'] not in ('container', 'media', 'published'):
            raise ProviderError('Instagram publishing checkpoint is invalid')
        if checkpoint['phase'] in ('media', 'published'):
            checkpoint['media_id'] = _id(value.get('media_id'), 'Instagram media')
    return checkpoint


def _instagram_permalink(value):
    if not isinstance(value, str) or len(value) > 8192 or re.search(r'[\x00-\x20\x7f\\]', value):
        raise ProviderError('Instagram returned an unexpected post link; review the remote media')
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == 'https' and parsed.hostname in ('instagram.com', 'www.instagram.com')
                 and parsed.port in (None, 443) and not parsed.username and not parsed.password
                 and re.fullmatch(r'/(?:reel|p|tv)/[A-Za-z0-9_-]{1,128}/?', parsed.path))
    except ValueError:
        valid = False
    if not valid:
        raise ProviderError('Instagram returned an unexpected post link; review the remote media')
    # Drop tracking queries/fragments rather than copying arbitrary provider data.
    return urlunsplit(('https', 'www.instagram.com', parsed.path.rstrip('/') + '/', '', ''))


def poll(provider, checkpoint, target, token, transport):
    """Advance a persisted checkpoint once; never loop or repeat an uncertain write."""
    _provider(provider)
    cp = _checkpoint(provider, checkpoint, target)
    token = _token(token)
    prefix = GRAPH + '/' + cp['version'] + '/'
    if provider == 'facebook':
        data = _data(transport.json('GET', prefix + cp['remote_id'] + '?fields=status', token=token))
        status = data.get('status')
        if not isinstance(status, dict):
            raise ProviderError('Facebook did not return a usable publication status')
        phases = [status.get(key) for key in ('uploading_phase', 'processing_phase', 'publishing_phase')]
        if status.get('video_status') in ('error', 'expired', 'upload_failed') or any(
                isinstance(p, dict) and (p.get('status') == 'error' or p.get('publish_status') == 'error'
                                        or p.get('error') or p.get('errors')) for p in phases):
            return _result('failed', cp, 'Facebook reported an upload, processing or publication failure')
        published = status.get('publishing_phase', {})
        if isinstance(published, dict) and published.get('publish_status') in ('draft', 'scheduled'):
            return _result('review', cp, 'Facebook returned a draft or scheduled state; review the remote reel')
        if isinstance(published, dict) and (published.get('publish_status') == 'published' or (
                published.get('publish_status') is None and published.get('status') in ('complete', 'completed')
                and status.get('video_status') == 'ready')):
            cp['phase'] = 'published'
            cp['url_source'] = 'canonical_video_id'
            return _result('published', cp, 'Facebook confirmed publication',
                           'https://www.facebook.com/reel/' + cp['remote_id'] + '/')
        return _result('processing', cp, 'Facebook is still processing or publishing the reel')
    if cp['phase'] == 'container':
        data = _data(transport.json('GET', prefix + cp['remote_id'] + '?fields=status_code', token=token))
        state = data.get('status_code')
        if state in ('ERROR', 'EXPIRED'):
            return _result('failed', cp, 'Instagram reported an invalid or expired media container')
        if state == 'PUBLISHED':
            # No media ID was durably captured; posting this container again is
            # not a recovery strategy. An operator must reconcile the remote post.
            return _result('review', cp, 'Instagram already published this container; reconcile its media ID before continuing')
        if state != 'FINISHED':
            if state != 'IN_PROGRESS':
                raise ProviderError('Instagram returned an unknown container status')
            return _result('processing', cp, 'Instagram is still processing the video')
        data = _call_write(transport, 'POST', prefix + cp['target_id'] + '/media_publish', token=token,
                           json_body={'creation_id': cp['remote_id']})
        cp.update(phase='media', media_id=_id(data.get('id'), 'Instagram media'))
        # Persist the acknowledged media ID before a later permalink read. A read
        # failure must not lead to another media_publish request.
        return _result('processing', cp, 'Instagram acknowledged publication; retrieving its post link next')
    data = _data(transport.json('GET', prefix + cp['media_id'] + '?fields=id,permalink,media_product_type', token=token))
    if _id(data.get('id'), 'Instagram media') != cp['media_id']:
        raise ProviderError('Instagram returned a different media identifier')
    if data.get('media_product_type') not in (None, 'REELS'):
        return _result('review', cp, 'Instagram returned media that was not identified as a reel')
    if not data.get('permalink'):
        return _result('processing', cp, 'Instagram acknowledged publication; its post link is not available yet')
    link = _instagram_permalink(data['permalink'])
    cp.update(phase='published', url_source='provider_permalink')
    return _result('published', cp, 'Instagram returned the published reel and its permalink', link)


def facebook_preflight(metadata, target, media):
    return preflight('facebook', metadata, target, media)


def instagram_preflight(metadata, target, media):
    return preflight('instagram', metadata, target, media)


def facebook_start(path, metadata, target, token, transport):
    return start('facebook', path, metadata, target, token, transport)


def instagram_start(path, metadata, target, token, transport):
    return start('instagram', path, metadata, target, token, transport)


def facebook_poll(checkpoint, target, token, transport):
    return poll('facebook', checkpoint, target, token, transport)


def instagram_poll(checkpoint, target, token, transport):
    return poll('instagram', checkpoint, target, token, transport)
