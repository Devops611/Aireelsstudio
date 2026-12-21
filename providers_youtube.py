"""YouTube resumable upload, explicit audience and owner processing verification."""
import math
import re
from pathlib import Path
from urllib.parse import urlencode
from provider_common import ProviderError, checked_url


def preflight(metadata,target,media):
    if not isinstance(metadata,dict) or not isinstance(target,dict):raise ProviderError('Choose a YouTube channel and publishing settings.')
    channel=target.get('id','')
    if not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',channel):raise ProviderError('Choose a channel discovered from the connected account.')
    title=metadata.get('title',''); description=metadata.get('description',''); hashtags=metadata.get('hashtags','')
    if not all(isinstance(v,str) for v in (title,description,hashtags)):raise ProviderError('YouTube metadata must be text.')
    if not 1<=len(title.strip())<=100 or '<' in title or '>' in title:raise ProviderError('YouTube title must contain 1–100 characters without angle brackets.')
    full='\n'.join(v for v in (description.strip(),hashtags.strip()) if v)
    if len(full.encode('utf-8'))>5000 or '<' in full or '>' in full:raise ProviderError('YouTube description and hashtags must fit 5,000 UTF-8 bytes without angle brackets.')
    visibility=metadata.get('visibility')
    if visibility not in ('private','unlisted','public'):raise ProviderError('Choose the YouTube audience explicitly.')
    if type(metadata.get('made_for_kids')) is not bool:raise ProviderError('Confirm whether the video is made for children.')
    if type(metadata.get('contains_synthetic_media')) is not bool:raise ProviderError('Confirm whether the video contains realistic altered or synthetic media.')
    if not isinstance(media,dict) or not 0<media.get('size',0)<=500_000_000 or not 0<media.get('duration',0)<=900:
        raise ProviderError('This pilot accepts videos up to 500 MB and 15 minutes.')
    if not all(math.isfinite(float(media.get(k,0))) for k in ('size','duration')):raise ProviderError('Invalid video measurements.')
    return {'title':title.strip(),'description':full,'visibility':visibility,'made_for_kids':metadata['made_for_kids'],'contains_synthetic_media':metadata['contains_synthetic_media']}


def start(path,metadata,target,token,transport):
    # Parent runs preflight against measured media and freezes approved metadata.
    # Ordinary member uploads do not accept a target channel parameter. Verify
    # that the current token resolves to exactly the approved channel before any
    # write, rather than detecting an unintended destination only after upload.
    channels=transport.json('GET','https://www.googleapis.com/youtube/v3/channels?part=id&mine=true&maxResults=50',token=token)['data']
    items=channels.get('items',[]) if isinstance(channels,dict) else []
    if len(items)!=1 or not isinstance(items[0],dict) or items[0].get('id')!=target['id']:
        raise ProviderError('The active YouTube channel differs from the approved destination. Reconnect and discover the intended channel.')
    body={'snippet':{'title':metadata['title'],'description':metadata['description']},'status':{
        'privacyStatus':metadata['visibility'],'selfDeclaredMadeForKids':metadata['made_for_kids'],
        'containsSyntheticMedia':metadata['contains_synthetic_media']}}
    transport.mark_write()
    init=transport.json('POST','https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status',
        token=token,json_body=body,headers={'X-Upload-Content-Type':'video/mp4','X-Upload-Content-Length':str(Path(path).stat().st_size)})
    session=init['headers'].get('location') or init['headers'].get('Location')
    checked_url(session,'youtube',upload=True)
    transport.mark_write()
    result=transport.upload('PUT',session,path,token=token,headers={'Content-Type':'video/mp4'})
    data=result['data'];vid=data.get('id') if isinstance(data,dict) else None
    if result['status'] not in (200,201) or not isinstance(vid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):
        raise ProviderError('Upload completion was not confirmed. Review the channel before creating another upload.')
    if data.get('snippet',{}).get('channelId') not in (None,target['id']):
        raise ProviderError('The upload was associated with a different channel. Review it before continuing.')
    cp={'provider':'youtube','remote_id':vid,'channel_id':target['id'],'visibility':metadata['visibility']}
    return {'state':'processing','remote_id':vid,'url':'','detail':'Upload accepted. Waiting for YouTube processing.','checkpoint':cp}


def poll(checkpoint,target,token,transport):
    vid=checkpoint.get('remote_id','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid) or checkpoint.get('channel_id')!=target.get('id'):
        raise ProviderError('YouTube checkpoint does not match the approved channel.')
    result=transport.json('GET','https://www.googleapis.com/youtube/v3/videos?'+urlencode({'id':vid,'part':'snippet,status,processingDetails'}),token=token)
    items=result['data'].get('items',[])
    if len(items)!=1:return {'state':'review','remote_id':vid,'url':'','checkpoint':checkpoint,'detail':'YouTube did not return the uploaded video. Review the connected channel.'}
    video=items[0];status=video.get('status',{});processing=video.get('processingDetails',{}).get('processingStatus')
    if video.get('id')!=vid or video.get('snippet',{}).get('channelId')!=target['id']:
        raise ProviderError('YouTube status response does not match the approved video and channel.')
    if status.get('uploadStatus') in ('failed','rejected','deleted') or processing in ('failed','terminated'):
        return {'state':'failed','remote_id':vid,'url':'','checkpoint':checkpoint,'detail':'YouTube reports that the uploaded video could not be published.'}
    if status.get('uploadStatus')=='processed' or processing=='succeeded':
        privacy=status.get('privacyStatus')
        if privacy not in ('private','unlisted','public'):raise ProviderError('YouTube did not confirm the actual video audience.')
        return {'state':'published','remote_id':vid,'url':'https://www.youtube.com/watch?v='+vid,
                'visibility':privacy,'checkpoint':checkpoint,'detail':'YouTube processing succeeded; actual audience: '+privacy+'.'+(' Requested audience differs; review the channel settings.' if privacy!=checkpoint['visibility'] else '')}
    return {'state':'processing','remote_id':vid,'url':'','checkpoint':checkpoint,'detail':'YouTube is still processing the uploaded video.'}
