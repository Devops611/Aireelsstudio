"""Account-scoped strategy planning. Research inputs are user supplied, not live trends."""
import json, re
import content_calendar, studio_analytics, director, social
from duration_policy import validate_pacing_mode, validate_speed, validate_target

def generate(db,uid,x, *, generate=None, model_source=None, check_current=None):
    audience=str(x.get('audience','general')).strip()[:100]
    voice=str(x.get('voice','clear and helpful')).strip()[:200]
    research=str(x.get('research','')).strip()[:4000]
    language=x.get('language','en')
    if language not in ('en','bn'): raise ValueError('Invalid language')
    duration=validate_target(x.get('target_seconds',x.get('duration',15)),allow_auto=False)
    if 'duration' in x and 'target_seconds' in x and validate_target(x['duration'],allow_auto=False)!=duration:
        raise ValueError('Strategy duration and target_seconds must agree')
    pacing_mode=validate_pacing_mode(x.get('pacing_mode','exact'),x.get('target_seconds',x.get('duration')))
    speed=validate_speed(x.get('speed',0))
    calendar=content_calendar.plan(x)
    provider=x.get('provider','template')
    # The legacy Agent form also sends its selected social destination in
    # provider while providers carries the calendar list. Keep that request
    # template-based; connection explicitly selects the model route.
    if provider in social.PROVIDERS: provider='template'
    if provider not in ('template','ai','connection'): raise ValueError('Invalid Director provider')
    if provider!='template' and len(calendar)>8: raise ValueError('Connected-model planning is limited to eight videos per request')
    report=studio_analytics.report(db,uid)
    jobs={j['id']:j for j in report['jobs'] if j['status']=='published'}
    ranked=sorted((r for r in report['latest'] if r['job'] in jobs and r['views'] is not None),key=lambda r:r['views'],reverse=True)[:3]
    evidence=[{'provider':jobs[r['job']]['provider'],'title':json.loads(jobs[r['job']]['metadata']).get('title',''),'views':r['views']} for r in ranked]
    items=[]
    for i,item in enumerate(calendar):
        topic=item['title'][:150]
        script=director.plan({'topic':topic,'audience':audience,'language':language,'duration':duration,'pacing_mode':pacing_mode,'speed':speed,'provider':provider},generate=generate)
        items.append({**item,'hook':script['scenes'][0]['narration'],'script':script['scenes'],'hashtags':['#'+w for w in re.findall(r'\w+',x['topic'])[:5]],'production':{'topic':topic,'audience':audience,'language':language,'duration':script['target_seconds'],'pacing_mode':script['pacing_mode'],'speed':script['speed'],'count':1,'provider':provider}})
        if model_source is not None:
            from projects import model_source as safe_source
            items[-1]['model_source']=safe_source(model_source)
            items[-1]['production'].update(model_route_revision=model_source['route_revision'],model_connection_revision=model_source['connection_revision'])
    if check_current is not None: check_current()
    result={'source':provider,'audience':audience,'brand_voice':voice,'research_notes':research,'evidence':evidence,'recommendation':'Test variations of measured top topics; raw views are not normalized for age or reach.' if evidence else 'Collect public post metrics before making performance claims.','items':items}
    if model_source is not None: result['model_source']=safe_source(model_source)
    return result
