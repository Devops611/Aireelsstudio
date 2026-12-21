"""Restricted outbound provider transport. No redirects, raw errors or hidden retries."""
from __future__ import annotations
import http.client
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

class ProviderError(ValueError):
    """A fixed, operator-safe validation/protocol message."""

class ProviderTransportError(RuntimeError):
    def __init__(self, message='Provider request failed. Inspect the connection before retrying.', *, status=None, uncertain=False):
        super().__init__(message)
        self.status, self.uncertain = status, uncertain

HOSTS = {
    'youtube': {'www.googleapis.com', 'youtube.googleapis.com', 'upload.youtube.com', 'oauth2.googleapis.com', 'accounts.google.com'},
    'facebook': {'graph.facebook.com', 'rupload.facebook.com'},
    'instagram': {'graph.facebook.com', 'rupload.facebook.com', 'graph.instagram.com', 'api.instagram.com'},
    'linkedin': {'api.linkedin.com', 'www.linkedin.com'},
    'tiktok': {'open.tiktokapis.com'},
    'twitter': {'api.twitter.com', 'api.x.com'},
}


def checked_url(url, provider, *, upload=False):
    if not isinstance(url,str) or len(url)>8192 or re.search(r'[\x00-\x20\x7f\\]',url):
        raise ProviderError('Provider returned an invalid URL.')
    try:
        p=urllib.parse.urlsplit(url)
        valid=(p.scheme=='https' and p.hostname in HOSTS.get(provider,set()) and p.port in (None,443)
               and not p.username and not p.password and not p.fragment)
    except ValueError:
        valid=False
    if not valid:
        raise ProviderError('Provider endpoint is not allowed.')
    if provider=='linkedin' and p.hostname=='www.linkedin.com' and not p.path.startswith(('/dms-uploads/','/dms-mpf-uploads/','/oauth/v2/')):
        raise ProviderError('LinkedIn endpoint is not allowed.')
    if upload and provider=='youtube' and p.hostname not in {'www.googleapis.com','youtube.googleapis.com','upload.youtube.com'}:
        raise ProviderError('YouTube upload endpoint is not allowed.')
    return url


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class LimitedReader:
    def __init__(self, stream, remaining): self.stream,self.remaining=stream,remaining
    def read(self, size=-1):
        if self.remaining<=0:return b''
        data=self.stream.read(min(self.remaining, size if size>=0 else self.remaining))
        self.remaining-=len(data)
        return data

class Transport:
    """One request per call; mutation permission must be freshly marked.

    The publishing worker supplies on_write, which atomically records a possible
    remote effect under the current lease before any request bytes may be sent.
    OAuth/target discovery uses a separate transport with no publishing callback.
    """
    def __init__(self, provider, on_write=None, timeout=30, opener=None):
        if provider not in HOSTS:raise ProviderError('Unsupported provider.')
        self.provider,self.on_write,self.timeout=provider,on_write,timeout
        self.opener=opener or urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self._marked=False

    def mark_write(self):
        if self.on_write:self.on_write()
        self._marked=True

    def _request(self, method, url, *, token=None, data=None, headers=None, upload=False):
        method=method.upper(); checked_url(url,self.provider,upload=upload)
        mutating=method not in {'GET','HEAD'}
        if mutating and not self._marked:raise ProviderError('Remote write requires an active publishing lease or explicit connection action.')
        self._marked=False
        h={'Accept':'application/json',**(headers or {})}
        if token:
            if not isinstance(token,str) or re.search(r'[\r\n\x00]',token):raise ProviderError('Invalid provider credentials.')
            h['Authorization']='Bearer '+token
        # A signed LinkedIn upload URL is authenticated by its own signature.
        if upload and self.provider=='linkedin':h={k:v for k,v in h.items() if not isinstance(k,str) or k.lower()!='authorization'}
        for key,value in h.items():
            if not isinstance(key,str) or not isinstance(value,str) or re.search(r'[\r\n\x00]',value) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+",key):
                raise ProviderError('Invalid provider request headers.')
        req=urllib.request.Request(url,data=data,headers=h,method=method)
        try:
            try:response=self.opener.open(req,timeout=self.timeout)
            except urllib.error.HTTPError as error:response=error
            with response:
                status=response.status
                raw=response.read(2*1024*1024+1)
                if len(raw)>2*1024*1024:raise ProviderTransportError('Provider response exceeded the supported size.',status=status,uncertain=mutating)
                if status>=400 or (300<=status<400 and status!=308):
                    raise ProviderTransportError('Provider rejected the request (HTTP '+str(status)+').',status=status,uncertain=mutating)
                try:parsed=json.loads(raw) if raw.strip() else {}
                except (ValueError,UnicodeError):
                    raise ProviderTransportError('Provider returned an unreadable response.',status=status,uncertain=mutating)
                if not isinstance(parsed,(dict,list)):
                    raise ProviderTransportError('Provider returned an invalid response.',status=status,uncertain=mutating)
                return {'status':status,'headers':{str(k).lower():str(v) for k,v in response.headers.items()},'data':parsed}
        except ProviderTransportError:raise
        except (OSError,urllib.error.URLError,http.client.HTTPException,TimeoutError) as error:
            raise ProviderTransportError('Provider connection failed. No automatic upload retry was attempted.',uncertain=mutating) from None

    def json(self, method, url, token=None, json_body=None, form=None, headers=None):
        if json_body is not None and form is not None:raise ProviderError('Choose one request encoding.')
        h=dict(headers or {}); data=None
        if json_body is not None:
            data=json.dumps(json_body,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
            h['Content-Type']='application/json'
        elif form is not None:
            data=urllib.parse.urlencode(form).encode();h['Content-Type']='application/x-www-form-urlencoded'
        if data is not None:h['Content-Length']=str(len(data))
        return self._request(method,url,token=token,data=data,headers=h)

    def upload(self, method, url, path, token=None, headers=None, offset=0, length=None):
        path=Path(path)
        if path.is_symlink() or not path.is_file():raise ProviderError('Rendered video is unavailable.')
        total=path.stat().st_size
        if type(offset) is not int or not 0<=offset<total:raise ProviderError('Invalid upload byte range.')
        length=total-offset if length is None else length
        if type(length) is not int or not 0<length<=total-offset:raise ProviderError('Invalid upload byte range.')
        h={'Content-Type':'application/octet-stream',**(headers or {}),'Content-Length':str(length)}
        with path.open('rb') as f:
            f.seek(offset)
            result=self._request(method,url,token=token,data=LimitedReader(f,length),headers=h,upload=True)
        return result
